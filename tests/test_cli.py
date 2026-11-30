import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel

from vikram.agents import get_catalog
from vikram.cli import main


class CliTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(override_allow_model_requests(False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)

    def test_default_agent_uses_planners_answer(self):
        def respond(messages, info):
            if not info.function_tools:
                self.assertEqual(messages[-1].parts[-1].content, "Plan a picnic.")
                return ModelResponse(parts=[TextPart("Pack a blanket.")])
            for part in messages[-1].parts:
                if isinstance(part, ToolReturnPart):
                    self.assertEqual(part.content, "Pack a blanket.")
                    return ModelResponse(parts=[TextPart(f"The planner suggests: {part.content}")])
            args = {"agent_name": "planner", "task": "Plan a picnic."}
            return ModelResponse(parts=[ToolCallPart("delegate_task", args)])

        output = io.StringIO()
        with (
            patch("vikram.providers.model_for", return_value=FunctionModel(respond)),
            patch("sys.argv", ["vikram", "run", "Ask the planner for a picnic plan."]),
            redirect_stdout(output),
        ):
            self.assertEqual(main(), 0)
        self.assertEqual(output.getvalue().strip(), "The planner suggests: Pack a blanket.")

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
        output = io.BytesIO()
        stdout = io.TextIOWrapper(output, encoding="ascii")
        stream = io.TextIOWrapper(io.BytesIO(b"\n".join(lines)))
        with (
            stream,
            patch("vikram.providers.model_for", return_value=FunctionModel(respond)),
            patch("sys.argv", ["vikram", "stdio"]),
            patch("sys.stdin", stream),
            redirect_stdout(stdout),
        ):
            self.assertEqual(main(), 0)
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), len(lines))
        self.assertEqual(
            [r["code"] for r in replies[:4]], ["invalid_request"] * 3 + ["unknown_agent"]
        )
        self.assertEqual([r["agent"] for r in replies[4:]], ["planner", "vikram"])
        self.assertEqual([r["output"] for r in replies[4:]], ["First", "Café"])
        self.assertEqual(prompts, ["First", "Café"])
