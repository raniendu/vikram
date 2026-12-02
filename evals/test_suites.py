"""Offline checks for the comparison controls and grading."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel

from vikram.agents import get_catalog

from .__main__ import main


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)

    def compare(self, args, factory):
        output = io.StringIO()
        with (
            override_allow_model_requests(False),
            patch(
                "vikram.providers.model_for",
                side_effect=lambda provider, tag: factory(tag),
            ) as make_model,
            patch("sys.argv", ["evals", *args]),
            redirect_stdout(output),
        ):
            status = main()
        return (
            status,
            [json.loads(line) for line in output.getvalue().splitlines()],
            make_model,
        )

    def test_harnesses_share_model_and_grade_actual_handoff(self):
        def respond(messages, info):
            part = messages[-1].parts[-1]
            if (
                info.function_tools
                and not isinstance(part, ToolReturnPart)
                and "doubles" in part.content
            ):
                args = {
                    "agent_name": "coder",
                    "task": "Write a function that doubles a number.",
                }
                return ModelResponse(parts=[ToolCallPart("delegate_task", args)])
            return ModelResponse(parts=[TextPart("The coder helped.")])

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, VIKRAM_AGENTS_DIR=directory),
        ):
            for name in ("vikram", "coder"):
                (Path(directory) / f"{name}.toml").write_text(
                    f'name="{name}"\ndescription="Test"\nsystem_prompt="Test."\n'
                    'provider="ollama"\nmodel="shared-test-model"\n'
                )
            status, (team, standalone), make_model = self.compare(
                ["harness", "--agents", "vikram", "coder"],
                lambda name: FunctionModel(respond, model_name=name),
            )
        self.assertEqual(
            {c.args for c in make_model.call_args_list},
            {("ollama", "shared-test-model")},
        )
        self.assertEqual(team["experiment_metadata"]["model"], "shared-test-model")
        self.assertEqual(status, 1)
        team_case = next(
            c for c in team["cases"] if c["name"] == "explicit-coder-handoff"
        )
        self.assertEqual(team_case["metrics"]["model_requests"], 3)
        self.assertTrue(team_case["assertions"]["EqualsExpected"]["value"])
        standalone_case = next(
            c for c in standalone["cases"] if c["name"] == team_case["name"]
        )
        self.assertFalse(standalone_case["assertions"]["EqualsExpected"]["value"])

    def test_models_receive_matched_requests_and_incomplete_runs_are_unscored(self):
        seen = {"first": [], "second": []}

        def factory(name):
            def respond(messages, info):
                prompt = messages[0].parts[0].content
                seen[name].append((prompt, info.model_settings, info.function_tools))
                if name == "second" and "BZ-42" in prompt:
                    return ModelResponse(
                        parts=[TextPart("BZ-")], finish_reason="length"
                    )
                return ModelResponse(
                    parts=[TextPart("BZ-42" if "BZ-42" in prompt else "18")]
                )

            return FunctionModel(respond, model_name=name)

        status, (first, second), _ = self.compare(
            ["models", "--models", "first", "second", "--repeat", "2"], factory
        )
        self.assertEqual(status, 1)
        self.assertEqual(seen["first"], seen["second"])
        self.assertTrue(all(tools == [] for _, _, tools in seen["first"]))
        self.assertEqual(len(first["cases"]), 4)
        self.assertTrue(
            all(c["assertions"]["EqualsExpected"]["value"] for c in first["cases"])
        )
        self.assertEqual(len(second["cases"]), 2)
        self.assertEqual(len(second["failures"]), 2)

    def test_harness_checks_the_selected_delegation_tree_before_inference(self):
        def unexpected_request(messages, info):
            self.fail("The mismatched comparison reached inference")

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, VIKRAM_AGENTS_DIR=directory),
        ):
            for name, tag, delegates in (
                ("vikram", "a", ["coder"]),
                ("coder", "a", ["editor"]),
                ("editor", "b", []),
            ):
                (Path(directory) / f"{name}.toml").write_text(
                    f'name="{name}"\ndescription="Test"\nsystem_prompt="Test."\n'
                    f'provider="ollama"\nmodel="{tag}"\ndelegates={json.dumps(delegates)}'
                )
            with (
                self.assertRaises(SystemExit) as rejected,
                redirect_stderr(io.StringIO()) as errors,
            ):
                self.compare(
                    ["harness"],
                    lambda tag: FunctionModel(unexpected_request, model_name=tag),
                )
            self.assertEqual(rejected.exception.code, 2)
            self.assertIn("editor", errors.getvalue())
            self.assertIn("ollama:b", errors.getvalue())

            def answer(messages, info):
                return ModelResponse(parts=[TextPart("Done")])

            get_catalog.cache_clear()
            _, (report,), _ = self.compare(
                ["harness", "--agents", "editor"],
                lambda tag: FunctionModel(answer, model_name=tag),
            )
            self.assertEqual(report["experiment_metadata"]["model"], "b")
