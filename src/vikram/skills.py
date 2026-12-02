"""Expose skills from the user's shared and Vikram-specific libraries."""

import os
from pathlib import Path

from pydantic_ai.workspaces import LocalWorkspaceBackend
from pydantic_ai_harness import Skills


def skill_library() -> Skills:
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    if not data_home.is_absolute():
        data_home = home / ".local" / "share"
    return Skills(
        [data_home / "vikram" / "skills", home / ".agents" / "skills"],
        workspace=LocalWorkspaceBackend(home),
        duplicate_names="keep_first",
        read_files=True,
    )
