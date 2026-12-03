import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic_ai import CancellationToken
from pydantic_ai.exceptions import ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.messages import (
    ModelResponse,
    PartStartEvent,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import DeltaThinkingPart, DeltaToolCall, FunctionModel

from vikram.agents import get_catalog
from vikram.protocol import Completed, Failed, RunRequest
from vikram.runtime import TurnCancelled, TurnCompleted, run, run_turn
from vikram.turn_events import TurnEvents


def user_prompts(messages):
    return [
        part.content
        for message in messages
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]


def request(prompt, agent="vikram"):
    return RunRequest(version="1", agent=agent, prompt=prompt)


class TurnTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_DATA_HOME=home))
        self.enterContext(override_allow_model_requests(False))
        self.enterContext(patch("pydantic_ai.BANNER_ENABLED", False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)

    async def test_first_text_before_completion_and_successful_history_only(self):
        release = asyncio.Event()
        first_text = asyncio.Event()
        seen = []

        async def stream(messages, _info):
            prompts = user_prompts(messages)
            seen.append(prompts)
            if prompts[-1] == "First":
                yield {0: DeltaThinkingPart(content="not for display")}
                yield "First "
                await release.wait()
                yield "answer"
            elif prompts[-1] == "Fail":
                yield "unfinished"
                raise ModelHTTPError(503, "offline", body="private response")
            elif prompts[-1] == "Stop":
                yield "stopping"
                await asyncio.Future()
            else:
                yield "Follow-up answer"

        def stateless(messages, _info):
            seen.append(user_prompts(messages))
            return ModelResponse(parts=[TextPart("Stateless")])

        def observe(event):
            if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                first_text.set()

        with patch(
            "vikram.providers.model_for",
            return_value=FunctionModel(stateless, stream_function=stream),
        ):
            first = asyncio.create_task(
                run_turn(request("First"), (), observe, CancellationToken())
            )
            await asyncio.wait_for(first_text.wait(), 2)
            self.assertFalse(first.done())
            release.set()
            completed = await first
            assert isinstance(completed, TurnCompleted)
            self.assertEqual(completed.reply.output, "First answer")
            self.assertEqual(completed.reply.model_requests, 1)

            history = completed.history
            failure = await run_turn(
                request("Fail"), history, observe, CancellationToken()
            )
            assert isinstance(failure, Failed)
            self.assertEqual(failure.code, "model_error")
            self.assertNotIn("private response", failure.message)

            first_text.clear()
            token = CancellationToken()
            stopped = asyncio.create_task(
                run_turn(request("Stop"), history, observe, token)
            )
            await asyncio.wait_for(first_text.wait(), 2)
            token.cancel()
            self.assertIsInstance(await asyncio.wait_for(stopped, 2), TurnCancelled)

            followup = await run_turn(
                request("Retry"), history, observe, CancellationToken()
            )
            assert isinstance(followup, TurnCompleted)
            self.assertEqual(followup.reply.model_requests, 1)
            self.assertEqual(user_prompts(followup.history), ["First", "Retry"])
            self.assertEqual(user_prompts(history), ["First"])
            one_shot = await run(request("Independent"))
            assert isinstance(one_shot, Completed)
            self.assertEqual(one_shot.output, "Stateless")
        self.assertEqual(
            seen,
            [
                ["First"],
                ["First", "Fail"],
                ["First", "Stop"],
                ["First", "Retry"],
                ["Independent"],
            ],
        )

    async def test_real_handoff_reports_observed_lifecycle_and_counts_both_models(self):
        await self._exercise_handoff(stop=False)

    async def test_cancel_during_delegate_waits_for_child_cleanup(self):
        await self._exercise_handoff(stop=True)

    async def _exercise_handoff(self, *, stop):
        calls = []
        child_started, child_released, child_cleaned = (
            asyncio.Event() for _ in range(3)
        )

        async def stream(messages, info):
            calls.append("vikram")
            self.assertEqual(
                [tool.name for tool in info.function_tools], ["delegate_task"]
            )
            if isinstance(messages[-1].parts[-1], ToolReturnPart):
                self.assertEqual(messages[-1].parts[-1].content, "Child reply")
                yield "Final parent reply"
            else:
                yield {
                    0: DeltaToolCall(
                        "delegate_task",
                        json.dumps(
                            {
                                "agent_name": "coder",
                                "task": "Do not display this brief.",
                            }
                        ),
                        tool_call_id="handoff",
                    )
                }

        async def delegate(messages, info):
            calls.append("coder")
            self.assertEqual(info.function_tools, [])
            self.assertEqual(user_prompts(messages), ["Do not display this brief."])
            child_started.set()
            try:
                await child_released.wait()
            finally:
                child_cleaned.set()
            return ModelResponse(parts=[TextPart("Child reply")])

        def model_for(provider, model):
            self.assertEqual(provider, "ollama")
            if model == "north-mini-code-1.0:q4_K_M":
                return FunctionModel(delegate)
            self.assertEqual(model, "gemma4:26b-a4b-it-qat")
            return FunctionModel(stream_function=stream)

        handoff_visible = asyncio.Event()
        projection = TurnEvents()
        tools = []

        def observe(event):
            projection.accept(event)
            for call_id, row in projection.take_tools():
                self.assertEqual(call_id, "handoff")
                tools.append(row)
                if "coder · Started" in row:
                    handoff_visible.set()

        token = CancellationToken()
        with patch("vikram.providers.model_for", side_effect=model_for):
            task = asyncio.create_task(
                run_turn(request("Delegate"), (), observe, token)
            )
            await asyncio.wait_for(child_started.wait(), 2)
            await asyncio.wait_for(handoff_visible.wait(), 2)
            self.assertFalse(task.done())
            if stop:
                token.cancel()
            else:
                child_released.set()
            result = await asyncio.wait_for(task, 2)
        self.assertTrue(child_cleaned.is_set())
        if stop:
            self.assertIsInstance(result, TurnCancelled)
            projection.finish()
            tools.extend(row for _, row in projection.take_tools())
            self.assertIn("Tool · delegate_task → coder · Stopped", tools)
            self.assertEqual(calls, ["vikram", "coder"])
        else:
            assert isinstance(result, TurnCompleted)
            self.assertEqual(result.reply.model_requests, 3)
            self.assertEqual(result.reply.output, "Final parent reply")
            self.assertEqual(projection.take_preview(), "Final parent reply")
            self.assertEqual(tools[-1], "Tool · delegate_task → coder · Completed")
            self.assertEqual(calls, ["vikram", "coder", "vikram"])
        self.assertNotIn("Do not display this brief", "\n".join(tools))
        self.assertNotIn("Child reply", "\n".join(tools))

    async def test_budget_limit_and_fresh_usage_after_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "vikram.toml").write_text(
                'name="vikram"\ndescription="Count."\nsystem_prompt="Count words."\n'
                'provider="ollama"\nmodel="test"\nallowed_tools=["count_words"]\n',
                encoding="utf-8",
            )
            requests = 0

            async def stream(messages, _info):
                nonlocal requests
                requests += 1
                if user_prompts(messages)[-1] == "Loop":
                    yield {
                        0: DeltaToolCall(
                            "count_words",
                            '{"text":"one two"}',
                            tool_call_id=f"call-{requests}",
                        )
                    }
                else:
                    yield "Done"

            with (
                patch.dict(os.environ, VIKRAM_AGENTS_DIR=directory),
                patch(
                    "vikram.providers.model_for",
                    return_value=FunctionModel(stream_function=stream),
                ),
            ):
                first = await run_turn(
                    request("Loop"), (), lambda _: None, CancellationToken()
                )
                assert isinstance(first, Failed)
                self.assertEqual(first.code, "run_failed")
                self.assertIn("request_limit of 8", first.message)
                self.assertEqual(requests, 8)
                second = await run_turn(
                    request("Retry"), (), lambda _: None, CancellationToken()
                )
                assert isinstance(second, TurnCompleted)
                self.assertEqual(second.reply.model_requests, 1)
                self.assertEqual(requests, 9)

    async def test_interactive_model_failure_does_not_dump_response_parts(self):
        def fail(_messages, _info):
            raise UnexpectedModelBehavior(
                "invalid reply", body="private tool arguments"
            )

        async def stream(_messages, _info):
            yield "Partial"
            fail(_messages, _info)

        with patch(
            "vikram.providers.model_for",
            return_value=FunctionModel(fail, stream_function=stream),
        ):
            interactive = await run_turn(
                request("Example"), (), lambda _: None, CancellationToken()
            )
            noninteractive = await run(request("Example"))
        assert isinstance(interactive, Failed)
        assert isinstance(noninteractive, Failed)
        self.assertEqual(interactive.code, noninteractive.code)
        self.assertNotIn("private tool arguments", interactive.message)
        self.assertIn("private tool arguments", noninteractive.message)

    async def test_timeout_and_external_task_cancellation_are_distinct(self):
        waiting = asyncio.Event()

        async def stream(_messages, _info):
            yield "Partial"
            waiting.set()
            await asyncio.Future()

        with patch(
            "vikram.providers.model_for",
            return_value=FunctionModel(stream_function=stream),
        ):
            with patch("vikram.runtime._RUN_TIMEOUT_SECONDS", 0.02):
                outcome = await run_turn(
                    request("Timeout"), (), lambda _: None, CancellationToken()
                )
            assert isinstance(outcome, Failed)
            self.assertEqual(outcome.code, "run_failed")
            self.assertIn("exceeded", outcome.message)

            waiting.clear()
            token = CancellationToken()
            task = asyncio.create_task(
                run_turn(request("External stop"), (), lambda _: None, token)
            )
            await asyncio.wait_for(waiting.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(token.cancelled)
