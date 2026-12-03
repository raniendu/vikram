"""Private, history-aware CLI transport for the web worker."""

import asyncio
import json
import sys
from urllib.error import URLError
from urllib.request import urlopen

from pydantic import Field, ValidationError
from pydantic_ai import CancellationToken
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelResponse,
)

from ..protocol import Failed, RunRequest
from ..runtime import TurnCompleted, run_turn
from ..skills import skill_library
from ..turn_events import TurnEvents


class SessionRequest(RunRequest):
    history: list[ModelMessage] = Field(default_factory=list)


def active_context_size(model: str) -> int | None:
    # Use the loaded runner's actual allocation, not the model's maximum.
    try:
        with urlopen("http://127.0.0.1:11434/api/ps", timeout=2) as response:
            models = json.load(response)["models"]
        for item in models:
            if model in (item.get("name"), item.get("model")):
                size = item.get("context_length")
                return size if isinstance(size, int) and size > 0 else None
    except (OSError, URLError, ValueError, KeyError, TypeError):
        pass
    return None


async def execute(request: SessionRequest) -> dict:
    events = TurnEvents()
    tools = {}
    file_calls = {}
    files = set()
    capability_calls = {}
    loaded_capabilities = set()

    def observe(event):
        events.accept(event)
        tools.update(events.take_tools())
        if isinstance(event, FunctionToolCallEvent) and event.args_valid:
            name = event.part.tool_name
            args = event.part.args_as_dict()
            if name == "load_capability" and isinstance(args.get("id"), str):
                capability_calls[event.part.tool_call_id] = args["id"]
            elif name == "read_skill_file":
                file_calls[event.part.tool_call_id] = (
                    f"{args.get('skill')}/{args.get('path')}"
                )
            elif name == "load_skill":
                file_calls[event.part.tool_call_id] = f"{args.get('name')}/SKILL.md"
        if (
            isinstance(event, FunctionToolResultEvent)
            and event.part.outcome == "success"
        ):
            if filename := file_calls.get(event.tool_call_id):
                files.add(filename)

    outcome = await run_turn(request, request.history, observe, CancellationToken())
    events.finish()
    tools.update(events.take_tools())
    if loaded_capabilities:
        # Other deferred capabilities also use load_capability. Only identify
        # file-backed entries present in the skill catalog.
        library = await skill_library().load()
        files.update(
            f"{skill.name}/SKILL.md"
            for skill in library.skills
            if skill.name in loaded_capabilities
        )
    meta = {"tools": list(tools.values()), "files": sorted(files)}
    if not isinstance(outcome, TurnCompleted):
        failure = (
            outcome
            if isinstance(outcome, Failed)
            else Failed(code="run_failed", message="Run stopped.")
        )
        return {"reply": failure.model_dump(), **meta}
    last = next(
        (m for m in reversed(outcome.history) if isinstance(m, ModelResponse)), None
    )
    tokens = (
        (last.usage.total_tokens or None) if last and last.usage.input_tokens else None
    )
    return {
        "reply": outcome.reply.model_dump(),
        "history": ModelMessagesTypeAdapter.dump_python(
            list(outcome.history), mode="json"
        ),
        "tokens": tokens,
        "capacity": await asyncio.to_thread(active_context_size, outcome.reply.model),
        **meta,
    }


def serve_stdio() -> None:
    with asyncio.Runner() as runner:
        for line in sys.stdin.buffer:
            try:
                result = runner.run(execute(SessionRequest.model_validate_json(line)))
            except ValidationError:
                result = {
                    "reply": Failed(
                        code="invalid_request", message="Invalid session request."
                    ).model_dump()
                }
            sys.stdout.buffer.write(json.dumps(result).encode() + b"\n")
            sys.stdout.buffer.flush()
