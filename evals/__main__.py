import argparse
import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Iterable
from functools import partial
from pathlib import Path

import pydantic_ai
from pydantic import TypeAdapter
from pydantic_evals import Dataset
from pydantic_evals.reporting import EvaluationReport

from vikram import DEFAULT_AGENT, providers
from vikram.agents import AgentSpecError, get_catalog

from . import harness, models

ROOT = Path(__file__).resolve().parent.parent


def fingerprint(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


async def compare(args: argparse.Namespace) -> int:
    controls: dict[str, str | int] = {
        "track": args.track,
        "repeat": args.repeat,
        "judge": "EqualsExpected",
        "thinking": "provider default",
        "suite_sha256": fingerprint([ROOT / "evals" / f"{args.track}.py"]),
        "code_sha256": fingerprint(
            [Path(__file__).resolve(), *(ROOT / "src/vikram").rglob("*.py")]
        ),
        "lock_sha256": fingerprint([ROOT / "uv.lock"]),
    }
    if args.track == "harness":
        specs = get_catalog().specs
        definitions = {name: spec.model_dump() for name, spec in specs.items()}
        controls["agent_specs_sha256"] = hashlib.sha256(
            json.dumps(definitions, sort_keys=True).encode()
        ).hexdigest()
        candidates = [
            (
                agent,
                specs[agent].provider,
                specs[agent].model,
                partial(harness.observe, agent=agent),
            )
            for agent in args.agents
        ]
        return await compare_suite(
            harness.suite, candidates, controls, repeat=args.repeat
        )

    candidates = [
        (
            "direct",
            "ollama",
            tag,
            partial(models.answer, model=providers.model_for("ollama", tag)),
        )
        for tag in args.models
    ]
    return await compare_suite(models.suite, candidates, controls, repeat=args.repeat)


async def compare_suite[OutputT](
    suite: Dataset[str, OutputT, None],
    candidates: Iterable[tuple[str, str, str, Callable[[str], Awaitable[OutputT]]]],
    controls: dict[str, str | int],
    *,
    repeat: int,
) -> int:
    adapter = TypeAdapter(EvaluationReport)
    exit_code = 0
    for agent, provider, tag, task in candidates:
        report = await suite.evaluate(
            task,
            name=f"{suite.name}/{agent}/{tag}",
            metadata={**controls, "agent": agent, "provider": provider, "model": tag},
            repeat=repeat,
            max_concurrency=1,
            task_timeout=120,
            progress=False,
        )
        print(adapter.dump_json(report).decode(), flush=True)
        if report.failures or any(
            case.evaluator_failures
            or any(not a.value for a in case.assertions.values())
            for case in report.cases
        ):
            exit_code = 1
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare Vikram harnesses or models on matched cases."
    )
    commands = parser.add_subparsers(dest="track", required=True)
    commands.add_parser("list", help="List the suites and their cases offline")
    harness_cmd = commands.add_parser(
        "harness", help="Compare agents with matching spec bindings"
    )
    harness_cmd.add_argument(
        "--agents", nargs="+", metavar="NAME", default=[DEFAULT_AGENT]
    )
    model_cmd = commands.add_parser(
        "models", help="Hold the direct model request fixed"
    )
    model_cmd.add_argument("--models", nargs="+", required=True, metavar="TAG")
    for command in (harness_cmd, model_cmd):
        command.add_argument(
            "--repeat", type=int, default=1, help="Independent attempts per case"
        )
    args = parser.parse_args()
    if args.track == "list":
        for suite in (harness.suite, models.suite):
            print(suite.name)
            for case in suite.cases:
                print(f"  {case.name}")
        return 0
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    if args.track == "harness":
        try:
            catalog = get_catalog()
        except AgentSpecError as exc:
            parser.error(str(exc))
        for name in args.agents:
            if name not in catalog.agents:
                parser.error(
                    f"Unknown agent {name!r}. Available agents: {', '.join(catalog.agents)}"
                )
        try:
            harness.check_bindings(catalog, args.agents)
        except ValueError as exc:
            parser.error(str(exc))
    pydantic_ai.BANNER_ENABLED = False
    return asyncio.run(compare(args))


if __name__ == "__main__":
    raise SystemExit(main())
