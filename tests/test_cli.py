import json
import unittest
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from typer.testing import CliRunner

from vikram.agents import get_catalog
from vikram.cli import app
from vikram.protocol import Failed


class CliTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(override_allow_model_requests(False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)
        self.runner = CliRunner()

    def test_help_does_not_require_a_valid_agent_catalog(self):
        with patch("vikram.cli.get_catalog", side_effect=AssertionError):
            root = self.runner.invoke(app, ["--help"], catch_exceptions=False)
            run = self.runner.invoke(app, ["run", "-h"], catch_exceptions=False)
        self.assertEqual(root.exit_code, 0)
        for command in ("agents", "run", "stdio"):
            self.assertIn(command, root.stdout)
        self.assertEqual(run.exit_code, 0)
        self.assertIn("--agent", run.stdout)
        self.assertIn("prompt", run.stdout)

    def test_invalid_agent_and_prompt_are_usage_errors(self):
        for args, message in (
            (["agents", "missing"], "Unknown agent 'missing'"),
            (["run", "--agent", "missing", "Hi"], "Available agents: vikram, planner"),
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

    def test_default_agent_uses_planners_answer(self):
        def respond(messages, info):
            if not info.function_tools:
                self.assertEqual(messages[-1].parts[-1].content, "Plan a picnic.")
                return ModelResponse(parts=[TextPart("Pack a blanket.")])
            for part in messages[-1].parts:
                if isinstance(part, ToolReturnPart):
                    self.assertEqual(part.content, "Pack a blanket.")
                    return ModelResponse(
                        parts=[TextPart(f"The planner suggests: {part.content}")]
                    )
            args = {"agent_name": "planner", "task": "Plan a picnic."}
            return ModelResponse(parts=[ToolCallPart("delegate_task", args)])

        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = self.runner.invoke(
                app,
                ["run", "Ask the planner for a picnic plan."],
                catch_exceptions=False,
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "The planner suggests: Pack a blanket.\n")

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
            b'{"version":"1","agent":"planner","prompt":"First"}',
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
        self.assertEqual([r["agent"] for r in replies[4:]], ["planner", "vikram"])
        self.assertEqual([r["output"] for r in replies[4:]], ["First", "Café"])
        self.assertEqual(prompts, ["First", "Café"])
