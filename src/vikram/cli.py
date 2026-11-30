import argparse
import asyncio
import sys

import pydantic_ai
from pydantic import ValidationError

from . import DEFAULT_AGENT
from .agents import AgentSpecError, get_catalog
from .protocol import Failed, RunRequest
from .runtime import run


def invalid_request(error: ValidationError) -> Failed:
    issue = error.errors(include_input=False, include_url=False)[0]
    field = ".".join(map(str, issue["loc"])) or "request"
    return Failed(code="invalid_request", message=f"{field}: {issue['msg']}")


def stdio() -> int:
    with asyncio.Runner() as runner:
        for line in sys.stdin.buffer:
            try:
                request = RunRequest.model_validate_json(line)
            except ValidationError as exc:
                reply = invalid_request(exc)
            else:
                reply = runner.run(run(request))
            sys.stdout.buffer.write(reply.model_dump_json().encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
    return 0


def main() -> int:
    pydantic_ai.BANNER_ENABLED = False
    parser = argparse.ArgumentParser(prog="vikram", description="Run Vikram's agent team.")
    try:
        catalog = get_catalog()
    except AgentSpecError as exc:
        parser.error(str(exc))
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("agents", help="List agents or inspect one agent's configuration")
    listing.add_argument("name", nargs="?", choices=catalog.agents, help="Show the resolved spec as JSON")
    single = commands.add_parser("run", help="Send one request")
    single.add_argument("prompt")
    single.add_argument("--agent", choices=catalog.agents, default=DEFAULT_AGENT)
    commands.add_parser("stdio", help="Read versioned JSON lines from stdin")
    args = parser.parse_args()

    if args.command == "agents":
        if args.name is not None:
            print(catalog.specs[args.name].model_dump_json(indent=2))
            return 0
        for name, agent in catalog.agents.items():
            label = " (default)" if name == DEFAULT_AGENT else ""
            print(f"{name}{label}  {agent.description}")
        return 0

    try:
        if args.command == "stdio":
            return stdio()
        try:
            request = RunRequest(version="1", agent=args.agent, prompt=args.prompt)
        except ValidationError as exc:
            parser.error(invalid_request(exc).message)
        reply = asyncio.run(run(request))
    except KeyboardInterrupt:
        return 130
    if isinstance(reply, Failed):
        print(reply.message, file=sys.stderr)
        return 1
    print(reply.output)
    return 0
