"""Shared execution; interactive turns accept and return history."""

import asyncio
from collections.abc import AsyncIterable, Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass

from pydantic_ai import AgentStreamEvent, CancellationToken, RunContext
from pydantic_ai.exceptions import (
    AgentRunError,
    ModelAPIError,
    ModelContextWindowExceededError,
    RunCancelled,
    UnexpectedModelBehavior,
)
from pydantic_ai.messages import ModelMessage
from pydantic_ai.usage import UsageLimits

from .agents import get_catalog
from .protocol import Completed, Failed, RunRequest

RUN_TIMEOUT_SECONDS = 120
MODEL_REQUEST_LIMIT = 8


@dataclass(frozen=True)
class TurnCompleted:
    reply: Completed
    history: tuple[ModelMessage, ...]


@dataclass(frozen=True)
class TurnCancelled:
    """The interactive cancellation token stopped this turn."""


@dataclass(frozen=True)
class _Interactive:
    history: Sequence[ModelMessage]
    on_event: Callable[[AgentStreamEvent], None]
    token: CancellationToken

    async def observe(
        self, _ctx: RunContext, events: AsyncIterable[AgentStreamEvent]
    ) -> None:
        async for event in events:
            self.on_event(event)


async def run(request: RunRequest) -> Completed | Failed:
    outcome = await _execute(request, None)
    if isinstance(outcome, TurnCompleted):
        return outcome.reply
    if isinstance(outcome, Failed):
        return outcome
    raise RuntimeError("A stateless run has no interactive cancellation token.")


async def run_turn(
    request: RunRequest,
    history: Sequence[ModelMessage],
    on_event: Callable[[AgentStreamEvent], None],
    token: CancellationToken,
) -> TurnCompleted | Failed | TurnCancelled:
    return await _execute(request, _Interactive(history, on_event, token))


async def _execute(
    request: RunRequest, interactive: _Interactive | None
) -> TurnCompleted | Failed | TurnCancelled:
    catalog = get_catalog()
    agent = catalog.agents.get(request.agent)
    if agent is None:
        return Failed(code="unknown_agent", message=f"Unknown agent {request.agent!r}.")
    spec = catalog.specs[request.agent]
    try:
        async with asyncio.timeout(RUN_TIMEOUT_SECONDS), agent:
            limits = UsageLimits(request_limit=MODEL_REQUEST_LIMIT)
            if interactive is None:
                result = await agent.run(request.prompt, usage_limits=limits)
            else:
                result = await agent.run(
                    request.prompt,
                    usage_limits=limits,
                    message_history=deepcopy(tuple(interactive.history)),
                    event_stream_handler=interactive.observe,
                    cancellation_token=interactive.token,
                )
    except TimeoutError:
        return Failed(
            code="run_failed",
            message=f"The run exceeded {RUN_TIMEOUT_SECONDS} seconds.",
        )
    except ModelAPIError as exc:
        if interactive is not None and isinstance(exc, ModelContextWindowExceededError):
            return Failed(
                code="model_error",
                message="The model's context limit was reached. Use /new to clear this chat.",
            )
        return Failed(
            code="model_error",
            message=f"{type(exc).__name__} for {exc.model_name}. "
            "Check that Ollama is running and the selected model is installed and supports tools.",
        )
    except AgentRunError as exc:
        if (
            isinstance(exc, RunCancelled)
            and interactive
            and interactive.token.cancelled
        ):
            return TurnCancelled()
        if interactive is not None and isinstance(exc, UnexpectedModelBehavior):
            # The exception can embed raw response parts, including thinking
            # text and tool arguments. Keep those out of the transcript.
            return Failed(
                code="run_failed", message="The model did not produce a usable reply."
            )
        return Failed(code="run_failed", message=str(exc))

    reply = Completed(
        agent=request.agent,
        provider=spec.provider,
        model=spec.model,
        model_requests=result.usage.requests,
        output=result.output,
    )
    history = tuple(result.all_messages()) if interactive is not None else ()
    return TurnCompleted(reply, history)
