"""Observe the production agent's routing with one fixed model."""

from dataclasses import dataclass

from pydantic_ai import capture_run_messages
from pydantic_ai.messages import ToolCallPart, ToolReturnPart
from pydantic_evals import Case, Dataset
from pydantic_evals.dataset import increment_eval_metric, set_eval_attribute
from pydantic_evals.evaluators import EqualsExpected

from vikram.agents import AgentCatalog
from vikram.protocol import RunRequest
from vikram.runtime import run


@dataclass(frozen=True)
class ToolUse:
    tool: str
    target: str | None
    outcome: str


suite = Dataset[str, list[ToolUse], None](
    name="harness-routing-v2",
    cases=[
        Case(
            name="explicit-coder-handoff",
            inputs="Ask the coder for a Python function that doubles a number, then summarize its answer.",
            expected_output=[ToolUse("delegate_task", "coder", "success")],
        ),
        Case(
            name="direct-answer",
            inputs="Reply directly with the word READY. Use no tools.",
            expected_output=[],
        ),
    ],
    evaluators=[EqualsExpected()],
)


def check_bindings(catalog: AgentCatalog, agents: list[str]) -> None:
    """Keep harness comparisons matched across the selected agents and their delegates."""
    pending = list(agents)
    checked = set()
    reference = catalog.specs[agents[0]]
    while pending:
        name = pending.pop()
        if name in checked:
            continue
        spec = catalog.specs[name]
        if (spec.provider, spec.model) != (reference.provider, reference.model):
            raise ValueError(
                f"Harness comparison requires one binding. {reference.name!r} uses "
                f"{reference.provider}:{reference.model} and {name!r} uses {spec.provider}:{spec.model}. "
                "Use matching specs for this comparison."
            )
        checked.add(name)
        pending.extend(spec.delegates or [])


async def observe(prompt: str, *, agent: str) -> list[ToolUse]:
    with capture_run_messages() as messages:
        result = await run(RunRequest(version="1", agent=agent, prompt=prompt))
    if result.status == "failed":
        raise RuntimeError(f"{result.code}: {result.message}")

    set_eval_attribute("reply", result.output)
    increment_eval_metric("model_requests", result.model_requests)
    targets = {}
    observed = []
    for message in messages:
        for part in message.parts:
            if isinstance(part, ToolCallPart) and part.tool_name == "delegate_task":
                targets[part.tool_call_id] = part.args_as_dict().get("agent_name")
            elif isinstance(part, ToolReturnPart):
                target = targets.get(part.tool_call_id)
                observed.append(ToolUse(part.tool_name, target, part.outcome))
    return observed
