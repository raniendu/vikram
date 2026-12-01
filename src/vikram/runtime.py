"""Shared, stateless execution for every entry point."""

import asyncio

from pydantic_ai.exceptions import AgentRunError, ModelAPIError
from pydantic_ai.usage import UsageLimits

from .agents import get_catalog
from .protocol import Completed, Failed, RunRequest


async def run(request: RunRequest) -> Completed | Failed:
    catalog = get_catalog()
    agent = catalog.agents.get(request.agent)
    if agent is None:
        return Failed(code="unknown_agent", message=f"Unknown agent {request.agent!r}.")
    spec = catalog.specs[request.agent]
    try:
        async with asyncio.timeout(120), agent:
            result = await agent.run(
                request.prompt, usage_limits=UsageLimits(request_limit=8)
            )
    except TimeoutError:
        return Failed(code="run_failed", message="The run exceeded 120 seconds.")
    except ModelAPIError as exc:
        return Failed(
            code="model_error",
            message=f"{type(exc).__name__} for {exc.model_name}. "
            "Check that Ollama is running and the selected model is installed and supports tools.",
        )
    except AgentRunError as exc:
        return Failed(code="run_failed", message=str(exc))

    return Completed(
        agent=request.agent,
        provider=spec.provider,
        model=spec.model,
        model_requests=result.usage.requests,
        output=result.output,
    )
