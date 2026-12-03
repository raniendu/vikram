"""Project entry-agent events into text and tool status, without exposing payloads."""

import re
from dataclasses import dataclass

from pydantic_ai import AgentStreamEvent
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelResponseOrigin,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)
from pydantic_ai_harness.sub_agents import (
    DelegationFinishedEvent,
    DelegationStartedEvent,
)

from .agents.tools import DELEGATE_TOOL

# Match control strings before single controls, including their 8-bit forms.
_TERMINAL_CONTROL = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c]*(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[P^_X]|[\x90\x98\x9e\x9f])[^\x1b\x9c]*(?:\x1b\\|\x9c|$)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    r"|\x1b[ -/]*[0-~]"
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"
)


def display_text(text: str) -> str:
    """Keep line feeds and tabs, but remove terminal control sequences."""
    return _TERMINAL_CONTROL.sub("", text.replace("\r\n", "\n"))


@dataclass
class _ToolCall:
    name: str
    start: str
    target: str | None = None
    delegation_outcome: str | None = None
    result: str | None = None

    def notice(self) -> str:
        label = f"{self.name} → {self.target}" if self.target else self.name
        return f"Tool · {label} · {self.result or self.start}"


_DELEGATION_LABELS = {
    "ok": "Completed",
    "timeout": "Timed out",
    "budget": "Budget reached",
    "failed": "Failed",
    "contained": "Failed",
    "cancelled": "Stopped",
    "error": "Failed",
}
_TOOL_LABELS = {
    "success": "Returned",
    "denied": "Denied",
    "failed": "Failed",
    "interrupted": "Stopped",
    "retried": "Retry requested",
}


class TurnEvents:
    """Accumulate only the latest response and changed tool rows for the next frame."""

    def __init__(self) -> None:
        self._origin: ModelResponseOrigin | None = None
        # The handler receives only the entry run's model stream. Clearing on
        # origin change keeps indices scoped to exactly one response attempt.
        self._text: dict[int, list[str]] = {}
        self._text_changed = False
        self._calls: dict[str, _ToolCall] = {}
        self._changed_calls: dict[str, None] = {}

    def _select_response(self, origin: ModelResponseOrigin | None) -> bool:
        current = self._origin
        if current is None and origin is None:
            return True
        if origin is None:
            return False
        if current is not None:
            if origin == current:
                return True
            if origin.run_id != current.run_id or not (
                origin.run_step > current.run_step or origin.supersedes(current)
            ):
                return False
        self._origin = origin
        self._text.clear()
        self._text_changed = True
        return True

    def accept(self, event: AgentStreamEvent) -> None:
        if isinstance(event, (PartStartEvent, PartDeltaEvent, PartEndEvent)):
            if not self._select_response(event.origin):
                return
            if isinstance(event, PartDeltaEvent):
                if isinstance(event.delta, TextPartDelta) and event.index in self._text:
                    self._text[event.index].append(event.delta.content_delta)
                    self._text_changed = True
            elif isinstance(event.part, TextPart):
                self._text[event.index] = [event.part.content]
                self._text_changed = True
            elif event.index in self._text:
                del self._text[event.index]
                self._text_changed = True
        elif isinstance(event, FunctionToolCallEvent):
            name = event.part.tool_name
            start = (
                "Started" if event.args_valid and name != DELEGATE_TOOL else "Requested"
            )
            self._calls[event.tool_call_id] = _ToolCall(name, start)
            self._changed_calls[event.tool_call_id] = None
        elif isinstance(event, FunctionToolResultEvent):
            if (call := self._calls.get(event.tool_call_id)) is not None:
                outcome = event.part.outcome
                call.result = _TOOL_LABELS[outcome]
                if call.delegation_outcome is not None and outcome == "success":
                    call.result = call.delegation_outcome
                elif (
                    call.name == DELEGATE_TOOL
                    and outcome == "success"
                    and not call.target
                ):
                    call.result = "Returned without a handoff"
                self._changed_calls[event.tool_call_id] = None
        elif isinstance(event, (DelegationStartedEvent, DelegationFinishedEvent)):
            call_id = event.tool_call_id
            if call_id is None or (call := self._calls.get(call_id)) is None:
                return
            if call.name != DELEGATE_TOOL or call.result is not None:
                return
            if isinstance(event, DelegationStartedEvent):
                # Harness emits this only after validating the target and checking its call budget.
                call.target = event.agent_name
                call.start = "Started"
                self._changed_calls[call_id] = None
            else:
                call.delegation_outcome = _DELEGATION_LABELS[event.outcome]

    def take_preview(self) -> str | None:
        if not self._text_changed:
            return None
        self._text_changed = False
        return "\n\n".join(
            display_text("".join(self._text[index])) for index in sorted(self._text)
        )

    def take_tools(self) -> list[tuple[str, str]]:
        rows = [
            (call_id, display_text(self._calls[call_id].notice()))
            for call_id in self._changed_calls
        ]
        self._changed_calls.clear()
        return rows

    def finish(self) -> None:
        for call_id, call in self._calls.items():
            if call.result is None:
                call.result = "Stopped"
                self._changed_calls[call_id] = None
