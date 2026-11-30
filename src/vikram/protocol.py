"""Version 1 of the private JSON-lines contract."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import DEFAULT_AGENT
from .providers import ProviderName


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal["1"]
    prompt: str = Field(pattern=r"\S")
    agent: str = DEFAULT_AGENT


class Completed(BaseModel):
    version: Literal["1"] = "1"
    status: Literal["completed"] = "completed"
    agent: str
    provider: ProviderName = "ollama"
    model: str
    model_requests: int
    output: str


class Failed(BaseModel):
    version: Literal["1"] = "1"
    status: Literal["failed"] = "failed"
    code: Literal["invalid_request", "unknown_agent", "model_error", "run_failed"]
    message: str
