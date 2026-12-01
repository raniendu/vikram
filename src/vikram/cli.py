import asyncio
import sys
from typing import Annotated

import pydantic_ai
import typer
from pydantic import ValidationError

from . import DEFAULT_AGENT
from .agents import AgentCatalog, AgentSpecError, get_catalog
from .protocol import Failed, RunRequest
from .runtime import run

app = typer.Typer(
    help="Run Vikram's agent team.",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
    rich_markup_mode=None,
)


def _load_catalog() -> AgentCatalog:
    pydantic_ai.BANNER_ENABLED = False
    try:
        return get_catalog()
    except AgentSpecError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc


def _require_agent(catalog: AgentCatalog, name: str, param_hint: str) -> None:
    if name not in catalog.agents:
        available = ", ".join(catalog.agents)
        raise typer.BadParameter(
            f"Unknown agent {name!r}. Available agents: {available}.",
            param_hint=param_hint,
        )


def invalid_request(error: ValidationError) -> Failed:
    issue = error.errors(include_input=False, include_url=False)[0]
    field = ".".join(map(str, issue["loc"])) or "request"
    return Failed(code="invalid_request", message=f"{field}: {issue['msg']}")


@app.command(help="List agents or inspect one agent's configuration.")
def agents(
    name: Annotated[
        str | None, typer.Argument(help="Show the resolved spec as JSON.")
    ] = None,
) -> None:
    catalog = _load_catalog()
    if name is not None:
        _require_agent(catalog, name, "NAME")
        print(catalog.specs[name].model_dump_json(indent=2))
        return
    for agent_name, agent in catalog.agents.items():
        label = " (default)" if agent_name == DEFAULT_AGENT else ""
        print(f"{agent_name}{label}  {agent.description}")


@app.command("run", help="Send one request.")
def run_prompt(
    prompt: Annotated[str, typer.Argument(help="The request to send.")],
    agent: Annotated[
        str, typer.Option("--agent", help="Agent name (see 'vikram agents').")
    ] = DEFAULT_AGENT,
) -> None:
    _require_agent(_load_catalog(), agent, "--agent")
    try:
        request = RunRequest(version="1", agent=agent, prompt=prompt)
    except ValidationError as exc:
        raise typer.BadParameter(
            invalid_request(exc).message, param_hint="PROMPT"
        ) from exc
    reply = asyncio.run(run(request))
    if isinstance(reply, Failed):
        typer.echo(reply.message, err=True)
        raise typer.Exit(1)
    print(reply.output)


@app.command(help="Read versioned JSON lines from stdin.")
def stdio() -> None:
    _load_catalog()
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
