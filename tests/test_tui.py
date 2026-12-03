import asyncio
import os
import tempfile
import unittest
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from pydantic_ai import AgentStreamEvent, CancellationToken
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from textual import events
from textual.widgets import Markdown, Static

from vikram.agents import get_catalog
from vikram.protocol import Completed, Failed, RunRequest
from vikram.runtime import TurnCancelled, TurnCompleted
from vikram.tui import AgentPicker, ConfirmReset, HelpDialog, VikramApp


def completed(prompt, output="Final answer", agent="vikram"):
    reply = Completed(agent=agent, model="test", model_requests=2, output=output)
    return TurnCompleted(reply, (ModelRequest(parts=[UserPromptPart(prompt)]),))


def contents(app, selector):
    return [str(row.content) for row in app.query().filter(selector).results(Static)]


@dataclass
class Call:
    request: RunRequest
    history: tuple[ModelMessage, ...]
    emit: Callable[[AgentStreamEvent], None]
    token: CancellationToken
    release: asyncio.Event = field(default_factory=asyncio.Event)
    result: TurnCompleted | Failed | TurnCancelled | Exception | None = None

    def finish(self, result):
        self.result = result
        self.release.set()


class Turns:
    def __init__(self):
        self.started: asyncio.Queue[Call] = asyncio.Queue()
        self.calls: list[Call] = []

    async def __call__(self, request, history, emit, token):
        call = Call(request, history, emit, token)
        self.calls.append(call)
        self.started.put_nowait(call)
        await call.release.wait()
        if isinstance(call.result, Exception):
            raise call.result
        return call.result

    async def next(self):
        return await asyncio.wait_for(self.started.get(), 2)


class TuiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.home))
        )
        self.enterContext(override_allow_model_requests(False))
        self.enterContext(patch("pydantic_ai.BANNER_ENABLED", False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)

    async def type_prompt(self, app, pilot, prompt):
        app.composer.focus()
        app.composer.load_text(prompt)
        await pilot.press("enter")

    async def test_composer_stream_and_safe_markdown(self):
        app = VikramApp(get_catalog(), "vikram")
        fake = Turns()
        with (
            patch("vikram.tui.run_turn", new=fake),
            patch.object(app, "open_url") as open_url,
        ):
            async with app.run_test(size=(100, 25)) as pilot:
                self.assertIn("gemma4:", contents(app, "#chat-header")[0])
                self.assertEqual(app.transcript.scroll_y, 0)
                self.assertIs(app.focused, app.composer)
                await pilot.press("space", "enter")
                self.assertEqual(fake.calls, [])
                app.composer.load_text("")
                await pilot.press("a", "alt+enter", "b", "f2")
                app.composer.post_message(events.Paste("[red]c\r\n\x1b[31md\x1b[0m"))
                await pilot.pause()
                self.assertEqual(app.composer.text, "a\nb\n[red]c\nd")
                self.assertEqual(fake.calls, [])
                await pilot.press("enter")
                call = await fake.next()
                self.assertEqual(call.request.prompt, "a\nb\n[red]c\nd")
                self.assertIn("[red]c", contents(app, ".turn > Static")[1])
                self.assertTrue(app.composer.read_only)
                await pilot.press("enter", "a", "f2")
                app.composer.post_message(events.Paste("No queue"))
                await pilot.pause()
                self.assertEqual(app.composer.text, "")
                self.assertEqual(len(fake.calls), 1)
                call.emit(PartStartEvent(index=0, part=TextPart("\x1b[31m**draft**")))
                call.emit(
                    FunctionToolCallEvent(
                        ToolCallPart(
                            "count_words", {"text": "private input"}, tool_call_id="a"
                        ),
                        args_valid=True,
                    )
                )
                await pilot.pause(0.08)
                self.assertEqual(contents(app, ".preview"), ["**draft**"])
                self.assertEqual(
                    contents(app, ".tool"), ["Tool · count_words · Started"]
                )
                self.assertRegex(contents(app, "#chat-footer")[0], r"Running \d+\.\d+s")
                call.emit(
                    FunctionToolResultEvent(
                        ToolReturnPart(
                            "count_words", "private output", tool_call_id="a"
                        )
                    )
                )
                final = (
                    "**Final** with [a link](https://example.com/x) and ![an image](https://example.com/y).\n\n"
                    "```python\nprint('ready')\n```\n\n"
                    "\x1b]52;c;NO_WRITE\x07<script>text only</script>"
                )
                call.finish(completed("prompt", final))
                await pilot.pause(0.08)
                self.assertEqual(contents(app, ".preview"), [])
                self.assertEqual(
                    contents(app, ".tool"), ["Tool · count_words · Returned"]
                )
                markdown = app.query_one(Markdown)
                self.assertEqual(len(app.walk_children(Markdown)), 1)
                self.assertEqual(len(markdown.query("MarkdownFence")), 1)
                paragraphs = contents(app, "MarkdownParagraph")
                self.assertIn("[a link](https://example.com/x)", str(paragraphs[0]))
                self.assertIn("![an image](https://example.com/y)", str(paragraphs[0]))
                self.assertNotIn("NO_WRITE", str(paragraphs))
                markdown.post_message(
                    Markdown.LinkClicked(markdown, "https://example.com/x")
                )
                await pilot.click("MarkdownParagraph")
                open_url.assert_not_called()
                self.assertIn("Idle · 2 requests", contents(app, "#chat-footer")[0])
                self.assertFalse(app.composer.read_only)

    async def test_follow_stops_when_scrolling_and_end_resumes_it(self):
        app = VikramApp(get_catalog(), "vikram")
        fake = Turns()
        with patch("vikram.tui.run_turn", new=fake):
            async with app.run_test(size=(49, 16)) as pilot:
                header = contents(app, "#chat-header")[0]
                self.assertEqual(header, "Vikram · vikram")
                self.assertNotIn("Alt+Enter", contents(app, "#chat-footer")[0])
                self.assertLess(
                    app.transcript.region.bottom, app.composer.region.bottom
                )
                await self.type_prompt(app, pilot, "Scroll")
                call = await fake.next()
                call.emit(PartStartEvent(index=0, part=TextPart("line\n" * 40)))
                await pilot.pause(0.08)
                self.assertTrue(app.transcript.is_vertical_scroll_end)
                await pilot.press("tab", "home")
                await pilot.pause(0.25)
                self.assertIs(app.focused, app.transcript)
                self.assertEqual(app.transcript.scroll_y, 0)
                call.emit(PartDeltaEvent(index=0, delta=TextPartDelta("more\n" * 30)))
                await pilot.pause(0.08)
                self.assertEqual(app.transcript.scroll_y, 0)
                await pilot.press("end")
                self.assertTrue(app.transcript.is_vertical_scroll_end)
                call.emit(PartDeltaEvent(index=0, delta=TextPartDelta("last\n" * 20)))
                await pilot.pause(0.08)
                self.assertTrue(app.transcript.is_vertical_scroll_end)
                call.finish(completed("Scroll", "final\n\n" * 25))
                await pilot.resize_terminal(90, 25)
                await pilot.pause(0.08)
                self.assertTrue(app.transcript.is_vertical_scroll_end)
                self.assertIn("gemma4:", contents(app, "#chat-header")[0])

    async def test_picker_and_reset_preserve_or_discard_chat_after_confirmation(self):
        app = VikramApp(get_catalog(), "vikram")
        fake = Turns()
        with patch("vikram.tui.run_turn", new=fake):
            async with app.run_test(size=(48, 16)) as pilot:
                await self.type_prompt(app, pilot, "  /agent  ")
                self.assertIsInstance(app.screen, AgentPicker)
                await pilot.press("enter")  # Same agent.
                self.assertNotIsInstance(app.screen, ConfirmReset)
                self.assertEqual(fake.calls, [])

                await self.type_prompt(app, pilot, "/unknown\n/agent")
                first = await fake.next()
                first_answer = completed("Committed")
                first.finish(first_answer)
                await pilot.pause(0.08)
                self.assertEqual(first.request.prompt, "/unknown\n/agent")
                await self.type_prompt(app, pilot, "/new")
                self.assertIsInstance(app.screen, ConfirmReset)
                await pilot.press("enter")  # Keep chat is the default.
                self.assertEqual(len(app.walk_children(Markdown)), 1)
                await self.type_prompt(app, pilot, "/agent")
                await pilot.press("down", "enter", "escape")
                self.assertEqual(contents(app, "#chat-header"), ["Vikram · vikram"])

                await self.type_prompt(app, pilot, " /help ")
                self.assertIsInstance(app.screen, HelpDialog)
                await pilot.press("escape")
                await self.type_prompt(app, pilot, " /new \nnot a command")
                followup = await fake.next()
                self.assertEqual(followup.history, first_answer.history)
                followup.finish(completed("Follow up"))
                await pilot.pause(0.08)
                await self.type_prompt(app, pilot, "/agent")
                await pilot.press("down", "enter")
                self.assertIsInstance(app.screen, ConfirmReset)
                await pilot.press("tab", "enter")
                self.assertEqual(contents(app, "#chat-header"), ["Vikram · coder"])
                self.assertEqual(len(app.transcript.rows.children), 0)
                first.emit(PartStartEvent(index=0, part=TextPart("late event")))

                await self.type_prompt(app, pilot, "Coder question")
                coder = await fake.next()
                self.assertEqual(coder.request.agent, "coder")
                self.assertEqual(coder.history, ())
                coder.finish(completed("Coder question", agent="coder"))
                await pilot.pause(0.08)
                self.assertEqual(contents(app, ".preview"), [])
                await self.type_prompt(app, pilot, "/new")
                await pilot.press("tab", "enter")
                self.assertEqual(len(app.transcript.rows.children), 0)
                await self.type_prompt(app, pilot, "Fresh question")
                fresh = await fake.next()
                self.assertEqual(fresh.history, ())
                fresh.finish(completed("Fresh question", agent="coder"))
                await pilot.pause(0.08)
                await self.type_prompt(app, pilot, "/exit")

    async def test_failed_and_stopped_turns_restore_prompt_and_do_not_commit(self):
        app = VikramApp(get_catalog(), "vikram")
        fake = Turns()
        with patch("vikram.tui.run_turn", new=fake):
            async with app.run_test() as pilot:
                await self.type_prompt(app, pilot, "Commit")
                previous = completed("Commit")
                (await fake.next()).finish(previous)
                await pilot.pause(0.08)

                await self.type_prompt(app, pilot, "Retry me")
                failing = await fake.next()
                failing.emit(
                    PartStartEvent(index=0, part=TextPart("Partial failed reply"))
                )
                failing.finish(
                    Failed(code="model_error", message="[red] Model unavailable.")
                )
                await pilot.pause(0.08)
                self.assertEqual(app.composer.text, "Retry me")
                self.assertEqual(
                    contents(app, ".notice"), ["Failed · [red] Model unavailable."]
                )
                await pilot.press("enter")
                cancelled = await fake.next()
                self.assertEqual(cancelled.history, previous.history)
                cancelled.emit(
                    PartStartEvent(index=0, part=TextPart("Partial stopped reply"))
                )
                await pilot.press("f1", "escape")
                self.assertFalse(cancelled.token.cancelled)
                await pilot.press("escape")
                self.assertTrue(cancelled.token.cancelled)
                cancelled.emit(
                    PartDeltaEvent(index=0, delta=TextPartDelta("stale delta"))
                )
                self.assertIn("Stopping", contents(app, "#chat-footer")[0])
                await pilot.press("enter")
                self.assertEqual(len(fake.calls), 3)
                # A late success must lose to the accepted stop.
                cancelled.finish(completed("Should not become history"))
                await pilot.pause(0.08)
                self.assertEqual(app.composer.text, "Retry me")
                self.assertEqual(
                    contents(app, ".preview"),
                    ["Partial failed reply", "Partial stopped reply"],
                )
                self.assertIn("Interrupted", contents(app, ".notice")[-1])
                self.assertEqual(len(app.walk_children(Markdown)), 1)
                await pilot.press("enter")
                unexpected = await fake.next()
                self.assertEqual(unexpected.history, previous.history)
                failing.emit(
                    PartStartEvent(index=0, part=TextPart("late failure event"))
                )
                unexpected.finish(ValueError("provider internals"))
                await pilot.pause(0.08)
                self.assertFalse(app.composer.read_only)
                self.assertEqual(app.composer.text, "Retry me")
                self.assertIn(
                    "Unexpected error (ValueError)", contents(app, ".notice")[-1]
                )
                self.assertNotIn("late failure event", contents(app, ".preview"))

    async def test_ctrl_q_from_modal_waits_for_worker_cleanup(self):
        app = VikramApp(get_catalog(), "vikram")
        fake = Turns()
        with (
            patch("vikram.tui.run_turn", new=fake),
            patch.object(app, "exit", wraps=app.exit) as exit_app,
        ):
            async with app.run_test() as pilot:
                await self.type_prompt(app, pilot, "Wait")
                call = await fake.next()
                await pilot.press("f1", "ctrl+c")
                self.assertIsInstance(app.screen, HelpDialog)
                self.assertTrue(call.token.cancelled)
                await pilot.press("ctrl+q")
                exit_app.assert_not_called()
                call.finish(TurnCancelled())
                await pilot.pause(0.08)
                exit_app.assert_called_once()

    async def test_ctrl_d_requires_empty_idle_composer(self):
        app = VikramApp(get_catalog(), "vikram")
        with patch.object(app, "exit", wraps=app.exit) as exit_app:
            async with app.run_test() as pilot:
                await pilot.press("x", "ctrl+d")
                self.assertEqual(app.composer.text, "x")
                exit_app.assert_not_called()
                await pilot.press("backspace", "ctrl+d")
                exit_app.assert_called_once()

    async def test_warnings_use_normal_filters_and_are_deduplicated_and_literal(self):
        async def warn(*_args):
            warnings.warn("[red]same\x1b[31m", stacklevel=1)
            warnings.warn("[red]same\x1b[31m", stacklevel=1)
            warnings.warn("ignored", DeprecationWarning, stacklevel=1)
            return completed("Warn")

        app = VikramApp(get_catalog(), "vikram")
        with warnings.catch_warnings(), patch("vikram.tui.run_turn", new=warn):
            warnings.simplefilter("ignore", DeprecationWarning)
            async with app.run_test() as pilot:
                await self.type_prompt(app, pilot, "Warn")
                await pilot.pause(0.08)
                self.assertEqual(
                    contents(app, ".notice"), ["Warning · UserWarning: [red]same"]
                )

    async def test_real_skill_argument_hint_warning_is_visible_in_chat(self):
        skill = self.home / "vikram" / "skills" / "offline-guide"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: offline-guide\ndescription: Offline guide.\nargument-hint: <name>\n---\n\nTest instructions.\n",
            encoding="utf-8",
        )

        async def stream(_messages, _info):
            yield "Offline answer"

        with patch(
            "vikram.providers.model_for",
            return_value=FunctionModel(stream_function=stream),
        ):
            app = VikramApp(get_catalog(), "coder")
            async with app.run_test() as pilot:
                self.assertEqual(contents(app, ".notice"), [])
                await self.type_prompt(app, pilot, "Check warnings")
                await pilot.pause(0.12)
                self.assertEqual(len(app.walk_children(Markdown)), 1)
                warning = next(
                    text for text in contents(app, ".notice") if "argument-hint" in text
                )
                self.assertTrue(warning.startswith("Warning · "))
                self.assertNotIn("Traceback", warning)
