import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import PropertyMock, patch

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from typer.testing import CliRunner

from vikram.agents import get_catalog
from vikram.cli import app
from vikram.protocol import Completed, Failed, RunRequest

VIKRAM_MODEL = "gemma4:26b-a4b-it-qat"
CODER_MODEL = "north-mini-code-1.0:q4_K_M"


class CliTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_DATA_HOME=home))
        self.enterContext(override_allow_model_requests(False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)
        self.runner = CliRunner()

    def test_help_does_not_require_a_valid_agent_catalog(self):
        with patch("vikram.cli.get_catalog", side_effect=AssertionError):
            root = self.runner.invoke(app, ["--help"], catch_exceptions=False)
            run = self.runner.invoke(app, ["run", "-h"], catch_exceptions=False)
        self.assertEqual(root.exit_code, 0)
        self.assertIn("--agent", root.stdout)
        self.assertIn("--plain", root.stdout)
        for command in ("agents", "run", "skills", "stdio"):
            self.assertIn(command, root.stdout)
        self.assertEqual(run.exit_code, 0)
        self.assertIn("--agent", run.stdout)
        self.assertIn("prompt", run.stdout)

    def test_bare_command_prompts_with_vikram(self):
        reply = Completed(
            agent="vikram", model="test", model_requests=1, output="Done."
        )
        with patch("vikram.cli.run", return_value=reply) as run:
            result = self.runner.invoke(
                app,
                [],
                input=" \nHello\nAnother request\n/exit\nIgnored\n",
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "Done.\nDone.\n")
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            [call.args[0] for call in run.await_args_list],
            [
                RunRequest(version="1", agent="vikram", prompt="Hello"),
                RunRequest(version="1", agent="vikram", prompt="Another request"),
            ],
        )

    def test_terminal_selection(self):
        for stdin, stdout, term, args, selected in (
            (True, True, "xterm", [], "vikram"),
            (True, True, "xterm", ["--agent", "coder"], "coder"),
            (False, True, "xterm", [], None),
            (True, False, "xterm", [], None),
            (True, True, "dumb", [], None),
            (True, True, "xterm", ["--plain"], None),
        ):
            with (
                self.subTest(stdin=stdin, stdout=stdout, term=term, args=args),
                patch.dict(os.environ, TERM=term),
                patch("vikram.tui.VikramApp") as tui,
                patch("vikram.cli._prompt_loop") as plain,
                patch("vikram.cli.sys", new_callable=PropertyMock) as streams,
            ):
                streams.stdin.isatty.return_value = stdin
                streams.stdout.isatty.return_value = stdout
                result = self.runner.invoke(app, args, catch_exceptions=False)
                self.assertEqual(result.exit_code, 0)
                if selected is None:
                    tui.assert_not_called()
                    plain.assert_called_once_with("vikram")
                else:
                    plain.assert_not_called()
                    tui.assert_called_once_with(get_catalog(), selected)
                    tui.return_value.run.assert_called_once_with()

    def test_terminal_validates_before_opening(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch("vikram.tui.VikramApp") as tui,
            patch("vikram.cli.sys", new_callable=PropertyMock) as streams,
            patch.dict(os.environ, TERM="xterm"),
        ):
            streams.stdin.isatty.return_value = streams.stdout.isatty.return_value = (
                True
            )
            invalid_agent = self.runner.invoke(
                app, ["--agent", "unknown"], catch_exceptions=False
            )
            get_catalog.cache_clear()
            with patch.dict(os.environ, VIKRAM_AGENTS_DIR=directory):
                invalid_spec = self.runner.invoke(app, [], catch_exceptions=False)
            self.assertEqual(invalid_agent.exit_code, 2)
            self.assertIn("Unknown agent", invalid_agent.stderr)
            self.assertEqual(invalid_spec.exit_code, 2)
            self.assertIn("Missing default agent", invalid_spec.stderr)
            tui.assert_not_called()

    def test_piped_prompt_does_not_import_textual_or_print_a_banner(self):
        script = (
            "import sys; from vikram.cli import app; app(standalone_mode=False); "
            "assert not any(name.split('.')[0] == 'textual' for name in sys.modules)"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            input="/exit\n",
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        self.assertEqual((result.stdout, result.stderr), ("", ""))

    def test_plain_is_root_only(self):
        for args in (
            ["--plain", "agents"],
            ["--plain", "run", "hi"],
            ["stdio", "--plain"],
        ):
            with self.subTest(args=args), patch("vikram.cli.get_catalog") as catalog:
                result = self.runner.invoke(app, args, catch_exceptions=False)
                self.assertEqual(result.exit_code, 2)
                self.assertIn("--plain", result.stderr)
                self.assertEqual(result.stdout, "")
                catalog.assert_not_called()

    def test_interactive_agent_override_continues_after_failure_until_eof(self):
        failure = Failed(code="model_error", message="Model unavailable.")
        reply = Completed(
            agent="coder", model="test", model_requests=1, output="A fix."
        )
        with patch("vikram.cli.run", side_effect=[failure, reply]) as run:
            result = self.runner.invoke(
                app,
                ["--agent", "coder"],
                input="First\nSecond\n",
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stderr, "Model unavailable.\n")
        self.assertEqual(result.stdout, "A fix.\n")
        self.assertEqual(
            [call.args[0] for call in run.await_args_list],
            [
                RunRequest(version="1", agent="coder", prompt="First"),
                RunRequest(version="1", agent="coder", prompt="Second"),
            ],
        )

    def test_one_shot_run_accepts_agent_before_or_after_subcommand(self):
        reply = Completed(
            agent="coder", model="test", model_requests=1, output="A fix."
        )
        for args in (
            ["--agent", "coder", "run", "Hi"],
            ["run", "--agent", "coder", "Hi"],
            ["--agent", "vikram", "run", "--agent", "coder", "Hi"],
        ):
            with (
                self.subTest(args=args),
                patch("vikram.cli.run", return_value=reply) as run,
            ):
                result = self.runner.invoke(app, args, catch_exceptions=False)
                self.assertEqual(result.exit_code, 0)
                run.assert_awaited_once_with(
                    RunRequest(version="1", agent="coder", prompt="Hi")
                )

    def test_invalid_agent_and_prompt_are_usage_errors(self):
        for args, message in (
            (["--agent", "missing"], "Unknown agent 'missing'"),
            (
                ["--agent", "coder", "stdio"],
                "Select an agent for interactive prompts or 'run'",
            ),
            (["agents", "missing"], "Unknown agent 'missing'"),
            (["run", "--agent", "missing", "Hi"], "Available agents: vikram, coder"),
            (["run", " "], "prompt:"),
        ):
            with self.subTest(args=args), patch("vikram.cli.run") as run:
                result = self.runner.invoke(app, args, catch_exceptions=False)
                self.assertEqual(result.exit_code, 2)
                self.assertIn(message, result.stderr)
                self.assertEqual(result.stdout, "")
                run.assert_not_called()

    def test_run_failure_writes_only_stderr(self):
        failure = Failed(code="model_error", message="Model unavailable.")
        with patch("vikram.cli.run", return_value=failure):
            result = self.runner.invoke(app, ["run", "Hi"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "Model unavailable.\n")

    def test_interrupt_exits_with_130(self):
        with patch("vikram.cli.run", side_effect=KeyboardInterrupt):
            result = self.runner.invoke(app, ["run", "Hi"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 130)
        self.assertEqual(result.stdout, "")

    def test_vikram_delegates_to_coder_with_its_own_model(self):
        requests = []

        def respond(tag, messages, info):
            requests.append(tag)
            self.assertNotIn("max_tokens", info.model_settings or {})
            if tag == CODER_MODEL:
                self.assertEqual(info.function_tools, [])
                self.assertEqual(
                    messages[-1].parts[-1].content, "Double a number in Python."
                )
                return ModelResponse(parts=[TextPart("return 2 * n")])
            self.assertEqual(tag, VIKRAM_MODEL)
            self.assertEqual(
                [tool.name for tool in info.function_tools], ["delegate_task"]
            )
            for part in messages[-1].parts:
                if isinstance(part, ToolReturnPart):
                    self.assertEqual(part.content, "return 2 * n")
                    return ModelResponse(
                        parts=[TextPart(f"The coder suggests: {part.content}")]
                    )
            args = {"agent_name": "coder", "task": "Double a number in Python."}
            return ModelResponse(parts=[ToolCallPart("delegate_task", args)])

        def make_model(provider, tag):
            self.assertEqual(provider, "ollama")
            return FunctionModel(
                lambda messages, info: respond(tag, messages, info), model_name=tag
            )

        with patch("vikram.providers.model_for", side_effect=make_model):
            result = self.runner.invoke(
                app,
                ["run", "Ask the coder for a small Python function."],
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "The coder suggests: return 2 * n\n")
        self.assertEqual(requests, [VIKRAM_MODEL, CODER_MODEL, VIKRAM_MODEL])

    def test_stdio_continues_after_errors_and_processes_independent_requests(self):
        prompts = []

        def respond(messages, info):
            self.assertEqual(len(messages), 1)
            prompt = messages[0].parts[-1].content
            prompts.append(prompt)
            return ModelResponse(parts=[TextPart(prompt)])

        lines = [
            b"no-json",
            b'{"version":"2","prompt":"unsupported"}',
            b'{"version":"1","prompt":" "}',
            b'{"version":"1","agent":"missing","prompt":"hello"}',
            b'{"version":"1","agent":"coder","prompt":"First"}',
            '{"version":"1","prompt":"Café"}'.encode(),
        ]
        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = CliRunner(charset="ascii").invoke(
                app, ["stdio"], input=b"\n".join(lines), catch_exceptions=False
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stderr, "")
        replies = [json.loads(line) for line in result.stdout_bytes.splitlines()]
        self.assertEqual(len(replies), len(lines))
        self.assertEqual(
            [r["code"] for r in replies[:4]],
            ["invalid_request"] * 3 + ["unknown_agent"],
        )
        self.assertEqual([r["agent"] for r in replies[4:]], ["coder", "vikram"])
        self.assertEqual([r["model"] for r in replies[4:]], [CODER_MODEL, VIKRAM_MODEL])
        self.assertEqual([r["output"] for r in replies[4:]], ["First", "Café"])
        self.assertEqual(prompts, ["First", "Café"])
