import asyncio
import os
import sys
from pathlib import Path
from typing import Annotated

import pydantic_ai
import typer
from pydantic import ValidationError

from . import DEFAULT_AGENT
from .agents import AgentCatalog, AgentSpecError, get_catalog
from .protocol import Failed, RunRequest
from .runtime import run
from .skills import skill_library

app = typer.Typer(
    help="Start an interactive Vikram prompt, or run a subcommand.",
    subcommand_metavar="[COMMAND [ARGS]...]",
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


def _prompt_loop(agent: str) -> None:
    interactive = sys.stdin.isatty()
    if interactive:
        typer.echo(f"Using {agent}. Enter a prompt, or /exit to quit.")

    with asyncio.Runner() as runner:
        while True:
            try:
                prompt = input("> " if interactive else "")
            except EOFError:
                return
            command = prompt.strip()
            if command == "/exit":
                return
            if not command:
                continue
            reply = runner.run(run(RunRequest(version="1", agent=agent, prompt=prompt)))
            if isinstance(reply, Failed):
                typer.echo(reply.message, err=True)
            else:
                print(reply.output)


@app.callback(invoke_without_command=True)
def launch(
    ctx: typer.Context,
    agent: Annotated[
        str | None,
        typer.Option("--agent", help="Agent for prompts or 'run' (default: vikram)."),
    ] = None,
    plain: Annotated[
        bool,
        typer.Option("--plain", help="Use the line prompt instead of full screen."),
    ] = False,
) -> None:
    if ctx.invoked_subcommand is None:
        name = DEFAULT_AGENT if agent is None else agent
        catalog = _load_catalog()
        _require_agent(catalog, name, "--agent")
        if (
            not plain
            and sys.stdin.isatty()
            and sys.stdout.isatty()
            and os.environ.get("TERM") != "dumb"
        ):
            from .tui import VikramApp

            VikramApp(catalog, name).run()
        else:
            _prompt_loop(name)
    elif plain:
        raise typer.BadParameter(
            "Use --plain only with the interactive prompt.", param_hint="--plain"
        )
    elif agent is not None and ctx.invoked_subcommand != "run":
        raise typer.BadParameter(
            "Select an agent for interactive prompts or 'run'.", param_hint="--agent"
        )
    else:
        ctx.obj = agent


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


@app.command(help="List the skills available to the bundled agents.")
def skills() -> None:
    catalog = asyncio.run(skill_library().load())
    available = [skill for skill in catalog.skills if skill.model_invocable]
    if not available:
        typer.echo("No model-invocable skills found.")
    for skill in available:
        typer.echo(f"{skill.name}  {skill.description}")
    for skipped in catalog.skipped:
        typer.echo(skipped.message, err=True)


@app.command("run", help="Send one request.")
def run_prompt(
    ctx: typer.Context,
    prompt: Annotated[str, typer.Argument(help="The request to send.")],
    agent: Annotated[
        str | None, typer.Option("--agent", help="Agent name (see 'vikram agents').")
    ] = None,
) -> None:
    if agent is None:
        selected_agent = ctx.find_object(str)
        agent = DEFAULT_AGENT if selected_agent is None else selected_agent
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
def stdio(
    session: Annotated[
        bool,
        typer.Option("--session", help="Use the private history-aware web transport."),
    ] = False,
) -> None:
    _load_catalog()
    if session:
        from .web.turn import serve_stdio

        serve_stdio()
        return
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


@app.command(help="Start the single-user web console on loopback.")
def web(
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8765,
    data_dir: Annotated[
        Path | None, typer.Option(help="Directory for sessions and schedules.")
    ] = None,
) -> None:
    from .web.server import serve

    _load_catalog()
    try:
        serve(port, data_dir)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


if __name__ == "__main__":
    app()
