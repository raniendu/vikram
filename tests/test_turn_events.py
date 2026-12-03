import unittest

from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelResponseOrigin,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai_harness.sub_agents import DelegationFinishedEvent

from vikram.turn_events import TurnEvents, display_text


class TurnEventTests(unittest.TestCase):
    def test_text_follows_latest_response_and_attempt(self):
        events = TurnEvents()
        first = ModelResponseOrigin(run_id="entry", run_step=1)
        replacement = ModelResponseOrigin(
            run_id="entry", run_step=1, execution_attempt=2
        )
        later = ModelResponseOrigin(run_id="entry", run_step=2)
        child = ModelResponseOrigin(run_id="delegate", run_step=3)

        events.accept(
            PartStartEvent(index=0, part=ThinkingPart("hidden"), origin=first)
        )
        events.accept(PartStartEvent(index=2, part=TextPart("old"), origin=first))
        events.accept(PartStartEvent(index=1, part=TextPart("part 1"), origin=first))
        events.accept(
            PartDeltaEvent(index=2, delta=TextPartDelta(" preview"), origin=first)
        )
        self.assertEqual(events.take_preview(), "part 1\n\nold preview")
        self.assertIsNone(events.take_preview())

        events.accept(
            PartStartEvent(index=2, part=ThinkingPart("hidden"), origin=replacement)
        )
        events.accept(
            PartDeltaEvent(index=2, delta=TextPartDelta("stale"), origin=first)
        )
        self.assertEqual(events.take_preview(), "")
        events.accept(
            PartStartEvent(index=1, part=TextPart("wrong"), origin=replacement)
        )
        events.accept(
            PartStartEvent(
                index=1, part=TextPart("replace the part"), origin=replacement
            )
        )
        events.accept(
            PartEndEvent(index=2, part=TextPart("end only"), origin=replacement)
        )
        self.assertEqual(events.take_preview(), "replace the part\n\nend only")

        events.accept(
            PartStartEvent(
                index=0, part=ToolCallPart("actual_tool", {"foo": "bar"}), origin=later
            )
        )
        self.assertEqual(events.take_preview(), "")
        self.assertEqual(events.take_tools(), [])
        events.accept(PartEndEvent(index=0, part=TextPart("final"), origin=later))
        events.accept(PartEndEvent(index=0, part=TextPart("child"), origin=child))
        events.accept(
            PartEndEvent(index=0, part=TextPart("too late"), origin=replacement)
        )
        self.assertEqual(events.take_preview(), "final")

    def test_unmatched_results_and_invalid_delegation_do_not_expose_payloads(self):
        events = TurnEvents()
        events.accept(
            FunctionToolCallEvent(
                ToolCallPart(
                    "delegate_task",
                    {"agent_name": "unvalidated", "task": "secret brief"},
                    tool_call_id="a",
                ),
                args_valid=True,
            )
        )
        events.accept(
            FunctionToolCallEvent(
                ToolCallPart("get_skill", {"name": "secret"}, tool_call_id="b"),
                args_valid=True,
            )
        )
        self.assertEqual(
            events.take_tools(),
            [
                ("a", "Tool · delegate_task · Requested"),
                ("b", "Tool · get_skill · Started"),
            ],
        )
        events.accept(
            FunctionToolResultEvent(
                ToolReturnPart("unknown", "payload", tool_call_id="unknown")
            )
        )
        events.accept(
            FunctionToolResultEvent(
                ToolReturnPart(
                    "delegate_task", "raw error", tool_call_id="a", outcome="retried"
                )
            )
        )
        events.finish()
        self.assertEqual(
            events.take_tools(),
            [
                ("a", "Tool · delegate_task · Retry requested"),
                ("b", "Tool · get_skill · Stopped"),
            ],
        )

    def test_subagent_failure_is_not_reported_as_successful_handoff(self):
        events = TurnEvents()
        events.accept(
            FunctionToolCallEvent(
                ToolCallPart("delegate_task", {}, tool_call_id="a"), args_valid=True
            )
        )
        events.accept(
            DelegationFinishedEvent(
                agent_name="coder",
                outcome="timeout",
                output="raw failure",
                truncated=False,
                duration_ms=5,
                usage=None,
                tool_call_id="a",
            )
        )
        events.accept(
            FunctionToolResultEvent(
                ToolReturnPart("delegate_task", "raw return", tool_call_id="a")
            )
        )
        self.assertEqual(
            events.take_tools(), [("a", "Tool · delegate_task · Timed out")]
        )

    def test_control_stripping_preserves_literal_markup_and_code_whitespace(self):
        self.assertEqual(
            display_text(
                "[red]x\x1b[31mY\x9b0m\x1b]52;c;secret\x07\x90other\x9c\x08\r\n\t```\x1b"
            ),
            "[red]xY\n\t```",
        )
        events = TurnEvents()
        events.accept(PartStartEvent(index=0, part=TextPart("a\x1b]52;c;sec")))
        self.assertEqual(events.take_preview(), "a")
        events.accept(PartDeltaEvent(index=0, delta=TextPartDelta("ret\x07b")))
        self.assertEqual(events.take_preview(), "ab")
