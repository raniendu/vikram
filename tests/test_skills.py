import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import FunctionModel
from typer.testing import CliRunner

from vikram.agents import get_catalog
from vikram.cli import app


def write_skill(library: Path, name: str, description: str) -> Path:
    directory = library / name
    references = directory / "references"
    references.mkdir(parents=True)
    (directory / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n"
        f"Read references/guide.md for the {name} procedure.\n",
        encoding="utf-8",
    )
    (references / "guide.md").write_text(f"Reference for {name}.", encoding="utf-8")
    return directory


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data_home = self.home / "data"
        self.installed = data_home / "vikram" / "skills"
        self.shared = self.home / ".agents" / "skills"
        self.enterContext(
            patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(data_home))
        )
        os.environ.pop("VIKRAM_AGENTS_DIR", None)
        self.enterContext(override_allow_model_requests(False))
        get_catalog.cache_clear()
        self.addCleanup(get_catalog.cache_clear)
        self.runner = CliRunner()

    def test_lists_both_libraries_and_prefers_the_installed_copy(self):
        write_skill(self.shared, "shared-guide", "Shared guide.")
        write_skill(self.shared, "overlap", "Shared copy.")
        write_skill(self.installed, "overlap", "Vikram copy.")
        with patch("vikram.providers.model_for", side_effect=AssertionError):
            result = self.runner.invoke(app, ["skills"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 0)
        self.assertIn("shared-guide  Shared guide.", result.stdout)
        self.assertIn("overlap  Vikram copy.", result.stdout)
        self.assertNotIn("Shared copy.", result.stdout)

    def test_lists_installed_skills_at_the_default_home_location(self):
        os.environ.pop("XDG_DATA_HOME", None)
        library = self.home / ".local" / "share" / "vikram" / "skills"
        write_skill(library, "local-guide", "Vikram guide.")
        result = self.runner.invoke(app, ["skills"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "local-guide  Vikram guide.\n")

    def test_agents_load_skill_instructions_and_read_references(self):
        write_skill(self.installed, "local-guide", "Vikram guide.")
        write_skill(self.shared, "shared-guide", "Shared guide.")
        for agent, name in (("vikram", "local-guide"), ("coder", "shared-guide")):
            with self.subTest(agent=agent):

                def respond(messages, info, name=name):
                    tools = {tool.name for tool in info.function_tools}
                    self.assertTrue(
                        tools <= {"load_capability", "read_skill_file", "delegate_task"}
                    )
                    parts = messages[-1].parts
                    part = next(
                        (p for p in parts if isinstance(p, ToolReturnPart)), None
                    )
                    if part is None:
                        self.assertIn("Vikram guide.", info.instructions or "")
                        self.assertIn("Shared guide.", info.instructions or "")
                        self.assertNotIn(
                            "Read references/guide.md", info.instructions or ""
                        )
                        return ModelResponse(
                            parts=[ToolCallPart("load_capability", {"id": name})]
                        )
                    if part.tool_name == "load_capability":
                        self.assertTrue(
                            any(
                                isinstance(p, UserPromptPart)
                                and isinstance(p.content, str)
                                and f"the {name} procedure" in p.content
                                for p in parts
                            )
                        )
                        args = {"skill": name, "path": "references/guide.md"}
                        return ModelResponse(
                            parts=[ToolCallPart("read_skill_file", args)]
                        )
                    self.assertIn(f"Reference for {name}.", str(part.content))
                    return ModelResponse(parts=[TextPart("Used the guide.")])

                get_catalog.cache_clear()
                with patch(
                    "vikram.providers.model_for", return_value=FunctionModel(respond)
                ):
                    result = self.runner.invoke(
                        app,
                        ["run", "--agent", agent, "Use the appropriate guide."],
                        catch_exceptions=False,
                    )
                self.assertEqual(result.exit_code, 0)
                self.assertEqual(result.stdout, "Used the guide.\n")

    def test_coder_can_load_a_skill_during_delegation(self):
        write_skill(self.installed, "local-guide", "Vikram guide.")

        def respond(messages, info):
            parts = messages[-1].parts
            if any(tool.name == "delegate_task" for tool in info.function_tools):
                returned = next(
                    (p for p in parts if isinstance(p, ToolReturnPart)), None
                )
                if returned is None:
                    args = {"agent_name": "coder", "task": "Use the local guide."}
                    return ModelResponse(parts=[ToolCallPart("delegate_task", args)])
                self.assertEqual(returned.content, "Coder used the guide.")
                return ModelResponse(parts=[TextPart("Handoff complete.")])
            if len(messages) == 1:
                self.assertIn("Vikram guide.", info.instructions or "")
                return ModelResponse(
                    parts=[ToolCallPart("load_capability", {"id": "local-guide"})]
                )
            self.assertIn("the local-guide procedure", str(parts))
            return ModelResponse(parts=[TextPart("Coder used the guide.")])

        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = self.runner.invoke(
                app, ["run", "Delegate to the coder."], catch_exceptions=False
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "Handoff complete.\n")

    def test_reference_symlink_cannot_read_an_outside_file(self):
        directory = write_skill(self.installed, "local-guide", "Vikram guide.")
        outside = self.home / "outside.txt"
        outside.write_text("Outside skill contents.", encoding="utf-8")
        (directory / "escape.txt").symlink_to(outside)

        def respond(messages, info):
            part = next(
                (p for p in messages[-1].parts if isinstance(p, ToolReturnPart)), None
            )
            if part is None:
                return ModelResponse(
                    parts=[ToolCallPart("load_capability", {"id": "local-guide"})]
                )
            if part.tool_name == "load_capability":
                args = {"skill": "local-guide", "path": "escape.txt"}
                return ModelResponse(parts=[ToolCallPart("read_skill_file", args)])
            self.assertEqual(part.outcome, "retried")
            self.assertNotIn("Outside skill contents.", str(part.content))
            return ModelResponse(parts=[TextPart("Read refused.")])

        with patch("vikram.providers.model_for", return_value=FunctionModel(respond)):
            result = self.runner.invoke(
                app, ["run", "Check the guide."], catch_exceptions=False
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.stdout, "Read refused.\n")
