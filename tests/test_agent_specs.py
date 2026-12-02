import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic_ai.messages import (
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from typer.testing import CliRunner

from vikram import agents
from vikram.cli import app

TEST_BINDING = 'provider="ollama"\nmodel="test-model"\n'


class AgentDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bundled = Path(agents.__file__).with_name("specs")
        shutil.copy(bundled / "vikram.toml", self.directory)
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=str(self.directory),
                XDG_DATA_HOME=str(self.directory),
                VIKRAM_AGENTS_DIR=str(self.directory),
            )
        )
        self.enterContext(override_allow_model_requests(False))
        agents.get_catalog.cache_clear()
        self.addCleanup(agents.get_catalog.cache_clear)
        self.runner = CliRunner()

    def test_new_spec_is_listed_callable_and_delegatable(self):
        (self.directory / "extra.toml").write_text(
            'name = "editor"\ndescription = "Edit text."\nsystem_prompt = "Preserve the meaning."\n'
            'provider = "ollama"\nmodel = "editing-model"\nallowed_tools = ["count_words"]\n'
            "[model_settings]\ntemperature = 0.25\nmax_tokens = 64\ntop_p = 0.9\nseed = 17\n"
            'stop_sequences = ["END"]\n'
        )

        def respond(tag, messages, info):
            tools = [tool.name for tool in info.function_tools]
            if "delegate_task" in tools:
                self.assertEqual(tag, "gemma4:26b-a4b-it-qat")
                self.assertEqual(tools, ["delegate_task"])
                self.assertNotIn("max_tokens", info.model_settings or {})
                for part in messages[-1].parts:
                    if isinstance(part, ToolReturnPart):
                        assert isinstance(part.content, str)
                        return ModelResponse(parts=[TextPart(part.content)])
                args = {"agent_name": "editor", "task": "Edit this."}
                return ModelResponse(parts=[ToolCallPart("delegate_task", args)])
            prompts = [
                p.content for p in messages[0].parts if isinstance(p, SystemPromptPart)
            ]
            self.assertEqual(tag, "editing-model")
            self.assertEqual(prompts, ["Preserve the meaning."])
            self.assertEqual(tools, ["count_words"])
            self.assertEqual(
                info.model_settings,
                {
                    "temperature": 0.25,
                    "max_tokens": 64,
                    "top_p": 0.9,
                    "seed": 17,
                    "stop_sequences": ["END"],
                },
            )
            for part in messages[-1].parts:
                if isinstance(part, ToolReturnPart):
                    self.assertEqual(part.content, 3)
                    return ModelResponse(parts=[TextPart("Edited.")])
            return ModelResponse(
                parts=[ToolCallPart("count_words", {"text": "One two three."})]
            )

        def bind(provider, tag):
            self.assertEqual(provider, "ollama")
            return FunctionModel(
                lambda messages, info: respond(tag, messages, info), model_name=tag
            )

        with patch("vikram.providers.model_for", side_effect=bind):
            listing = self.runner.invoke(app, ["agents"], catch_exceptions=False)
            self.assertEqual(listing.exit_code, 0)
            self.assertIn("editor  Edit text.", listing.stdout)
            for options in (["--agent", "editor"], []):
                with self.subTest(options=options):
                    result = self.runner.invoke(
                        app,
                        ["run", *options, "Please edit this."],
                        catch_exceptions=False,
                    )
                    self.assertEqual(result.exit_code, 0)
                    self.assertEqual(result.stdout, "Edited.\n")

    def test_invalid_catalogs_report_the_offending_file(self):
        spec = self.directory / "invalid.toml"
        for contents, problem in (
            ('name = "unterminated', "Invalid agent spec"),
            (TEST_BINDING + 'name = "extra"\ndescription = "Extra."', "system_prompt"),
            (
                TEST_BINDING
                + 'name = "x"\ndescription = "d"\nsystem_prompt = "s"\n[model_settings]\nunknown = 1',
                "unknown",
            ),
            (
                TEST_BINDING
                + 'name="x"\ndescription="d"\nsystem_prompt="s"\nallowed_tools=["missing"]',
                "Unknown tool",
            ),
            (
                'name="x"\ndescription="d"\nsystem_prompt="s"\nmodel="test-model"\nprovider="openai"',
                "provider",
            ),
            (
                TEST_BINDING
                + 'name="x"\ndescription="d"\nsystem_prompt="s"\nallowed_tools=["count_words","count_words"]',
                "Repeated tool",
            ),
            (
                TEST_BINDING
                + 'name="x"\ndescription="d"\nsystem_prompt="s"\nallowed_tools=[]\ndelegates=["vikram"]',
                "require",
            ),
            ((self.directory / "vikram.toml").read_text(), "Duplicate agent"),
        ):
            with self.subTest(problem=problem):
                spec.write_text(contents)
                result = self.runner.invoke(app, ["agents"], catch_exceptions=False)
                self.assertEqual(result.exit_code, 2)
                self.assertIn(str(spec), result.stderr)
                self.assertIn(problem, result.stderr)

    def test_startup_reports_missing_bindings_before_building_any_agent(self):
        path = self.directory / "specialist.toml"
        for binding, missing_fields in (
            ('model="test-model"', ["provider"]),
            ('provider="ollama"', ["model"]),
            ("", ["provider", "model"]),
        ):
            with self.subTest(missing=missing_fields):
                path.write_text(
                    'name="editor"\ndescription="Edit"\nsystem_prompt="Edit."\n'
                    + binding
                )
                with patch("vikram.providers.model_for") as factory:
                    result = self.runner.invoke(app, ["stdio"], catch_exceptions=False)
                self.assertEqual(result.exit_code, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(str(path), result.stderr)
                for field in missing_fields:
                    self.assertIn(f"{field}: Field required", result.stderr)
                factory.assert_not_called()

    def test_requires_the_default_coordinator(self):
        (self.directory / "vikram.toml").rename(self.directory / "excluded.txt")
        with self.assertRaisesRegex(
            agents.AgentSpecError, "Missing default agent 'vikram'"
        ):
            agents.get_catalog()

    def test_explicit_empty_allowlist_blocks_tools_on_the_default_agent(self):
        (self.directory / "vikram.toml").write_text(
            TEST_BINDING
            + 'name="vikram"\ndescription="Coordinator"\nsystem_prompt="Answer."\nallowed_tools=[]'
        )
        (self.directory / "editor.toml").write_text(
            TEST_BINDING
            + 'name="editor"\ndescription="Edit"\nsystem_prompt="Edit."\nallowed_tools=["count_words"]'
        )

        def respond(messages, info):
            self.assertEqual(info.function_tools, [])
            part = messages[-1].parts[-1]
            if isinstance(part, ToolReturnPart):
                self.assertEqual(part.outcome, "retried")
                return ModelResponse(parts=[TextPart("Tool unavailable.")])
            return ModelResponse(
                parts=[ToolCallPart("count_words", {"text": "One two"})]
            )

        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = self.runner.invoke(
                app, ["run", "Count the words."], catch_exceptions=False
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "Tool unavailable.\n")
        self.assertEqual(agents.get_catalog().specs["vikram"].delegates, [])

    def test_stdio_chooses_the_entry_model_for_each_request(self):
        (self.directory / "editor.toml").write_text(
            'name="editor"\ndescription="Edit"\nsystem_prompt="Edit."\nprovider="ollama"\nmodel="editing-model"'
        )
        lines = [
            json.dumps({"version": "1", "agent": name, "prompt": "Hi"})
            for name in ("vikram", "editor")
        ]
        lines.extend(
            json.dumps({"version": "1", "prompt": "Hi", key: "other"})
            for key in ("provider", "model")
        )
        data = "\n".join(lines).encode()

        def make_model(provider, tag):
            def respond(messages, info):
                return ModelResponse(parts=[TextPart(tag)])

            return FunctionModel(respond, model_name=tag)

        with patch("vikram.providers.model_for", side_effect=make_model):
            result = self.runner.invoke(
                app, ["stdio"], input=data, catch_exceptions=False
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stderr, "")
        replies = [json.loads(line) for line in result.stdout_bytes.splitlines()]
        expected = ["gemma4:26b-a4b-it-qat", "editing-model"]
        self.assertEqual([r["output"] for r in replies[:2]], expected)
        self.assertEqual([r["model"] for r in replies[:2]], expected)
        self.assertEqual([r["provider"] for r in replies[:2]], ["ollama", "ollama"])
        self.assertEqual(
            [r["code"] for r in replies[2:]], ["invalid_request", "invalid_request"]
        )

    def test_cli_rejects_model_override(self):
        for args in (
            ["--model", "other", "run", "Hi"],
            ["run", "--model", "other", "Hi"],
        ):
            with self.subTest(args=args):
                result = self.runner.invoke(app, args, catch_exceptions=False)
                self.assertEqual(result.exit_code, 2)
                self.assertIn("--model", result.stderr)

    def test_spec_routes_a_handoff_through_two_specialists(self):
        for name, routes in (
            ("vikram", ["editor"]),
            ("editor", ["reviewer"]),
            ("reviewer", []),
        ):
            (self.directory / f"{name}.toml").write_text(
                TEST_BINDING
                + f'name = "{name}"\ndescription = "{name} role"\nsystem_prompt = "{name}"\n'
                f"delegates = {json.dumps(routes)}\n"
            )

        visited = []

        def respond(messages, info):
            part = messages[-1].parts[-1]
            if isinstance(part, ToolReturnPart):
                assert isinstance(part.content, str)
                return ModelResponse(parts=[TextPart(part.content)])
            name = next(
                p.content for p in messages[0].parts if isinstance(p, SystemPromptPart)
            )
            visited.append(name)
            if name == "reviewer":
                self.assertFalse(info.function_tools)
                return ModelResponse(parts=[TextPart("Reviewed.")])
            target = "editor" if name == "vikram" else "reviewer"
            self.assertIn(f"{target} role", info.instructions)
            if name == "vikram":
                self.assertNotIn("reviewer role", info.instructions)
            args = {"agent_name": target, "task": "Review."}
            return ModelResponse(parts=[ToolCallPart("delegate_task", args)])

        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = self.runner.invoke(app, ["run", "Review."], catch_exceptions=False)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "Reviewed.\n")
        self.assertEqual(visited, ["vikram", "editor", "reviewer"])
        info = self.runner.invoke(app, ["agents", "vikram"], catch_exceptions=False)
        self.assertEqual(info.exit_code, 0)
        self.assertEqual(json.loads(info.stdout)["delegates"], ["editor"])

    def test_invalid_delegation_routes_fail_during_discovery(self):
        extra = self.directory / "editor.toml"
        for routes, problem in (
            (["missing"], "Unknown delegate"),
            (["vikram", "vikram"], "Repeated delegate"),
            (["editor"], "Delegation cycle"),
            (["vikram"], "Delegation cycle"),
        ):
            with self.subTest(routes=routes):
                extra.write_text(
                    TEST_BINDING
                    + 'name = "editor"\ndescription = "Edit"\nsystem_prompt = "Edit."\n'
                    f"delegates = {json.dumps(routes)}\n"
                )
                with self.assertRaisesRegex(agents.AgentSpecError, problem):
                    agents.get_catalog()
