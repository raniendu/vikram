"""Discover agent definitions and compose Vikram's Harness team."""

import os
import tomllib
from dataclasses import dataclass
from functools import cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Annotated, TypedDict

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)
from pydantic_ai import Agent
from pydantic_ai.capabilities import AgentCapability
from pydantic_ai.settings import ModelSettings
from pydantic_ai_harness import SubAgent, SubAgents

from .. import DEFAULT_AGENT, providers
from ..skills import skill_library
from .tools import DELEGATE_TOOL, FUNCTION_TOOLS


class GenerationSettings(TypedDict, total=False):
    temperature: Annotated[float, Field(ge=0, allow_inf_nan=False)]
    max_tokens: Annotated[int, Field(gt=0)]
    top_p: Annotated[float, Field(ge=0, le=1)]
    seed: int
    stop_sequences: list[str]


class AgentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str = Field(pattern=r"\S")
    system_prompt: str = Field(pattern=r"\S")
    provider: providers.ProviderName = Field(frozen=True)
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = (
        Field(frozen=True)
    )
    allowed_tools: list[str] | None = None
    delegates: list[str] | None = None
    skills: bool = False
    model_settings: GenerationSettings = Field(default_factory=GenerationSettings)
    max_calls: int = Field(default=2, gt=0)

    @field_validator("allowed_tools")
    @classmethod
    def validate_allowed_tools(cls, names: list[str] | None) -> list[str] | None:
        if names is not None:
            if len(names) != len(set(names)):
                raise ValueError("Repeated tool in allowed_tools")
            for name in names:
                if name != DELEGATE_TOOL and name not in FUNCTION_TOOLS:
                    raise ValueError(f"Unknown tool {name!r}")
        return names

    def resolve(self, default_delegates: list[str], origin: Path) -> "AgentSpec":
        targets = self.delegates if self.delegates is not None else default_delegates
        tools = self.allowed_tools
        if tools is None:
            tools = [DELEGATE_TOOL] if targets else []
        if DELEGATE_TOOL not in tools:
            if self.delegates:
                raise AgentSpecError(
                    f"Named delegates require {DELEGATE_TOOL!r} in allowed_tools in {origin}"
                )
            targets = []
        if not targets:
            tools = [tool for tool in tools if tool != DELEGATE_TOOL]
        return self.model_copy(update={"delegates": targets, "allowed_tools": tools})

    def build(self, delegates: list[SubAgent]) -> Agent:
        names = self.allowed_tools or []
        capabilities: list[AgentCapability] = []
        if self.skills:
            capabilities.append(skill_library())
        if DELEGATE_TOOL in names and delegates:
            capabilities.append(SubAgents(agents=delegates))
        return Agent(
            model=providers.model_for(self.provider, self.model),
            name=self.name,
            description=self.description,
            system_prompt=self.system_prompt,
            model_settings=ModelSettings(**self.model_settings),
            tools=[FUNCTION_TOOLS[name] for name in names if name != DELEGATE_TOOL],
            capabilities=capabilities,
        )


class AgentSpecError(ValueError):
    """An agent directory or definition could not be loaded."""


@dataclass
class AgentCatalog:
    specs: dict[str, AgentSpec]
    agents: dict[str, Agent]


def _compose(specs: dict[str, AgentSpec], origins: dict[str, Path]) -> AgentCatalog:
    specialists = [name for name in specs if name != DEFAULT_AGENT]
    resolved = {
        name: spec.resolve(specialists if name == DEFAULT_AGENT else [], origins[name])
        for name, spec in specs.items()
    }
    routes = {}
    for name, spec in resolved.items():
        targets = spec.delegates or []
        if len(set(targets)) != len(targets):
            raise AgentSpecError(f"Repeated delegate in {origins[name]}: {targets}")
        for target in targets:
            if target not in specs:
                raise AgentSpecError(f"Unknown delegate {target!r} in {origins[name]}")
        routes[name] = targets

    try:
        build_order = list(TopologicalSorter(routes).static_order())
    except CycleError as exc:
        cycle = list(reversed(exc.args[1]))
        raise AgentSpecError(
            f"Delegation cycle in {origins[cycle[0]]}: {' -> '.join(cycle)}"
        ) from exc

    built: dict[str, Agent] = {}
    for name in build_order:
        delegates = [
            SubAgent(built[target], max_calls=specs[target].max_calls)
            for target in routes[name]
        ]
        built[name] = resolved[name].build(delegates)
    return AgentCatalog(
        resolved, {name: built[name] for name in [DEFAULT_AGENT, *specialists]}
    )


@cache
def get_catalog() -> AgentCatalog:
    directory = Path(
        os.environ.get("VIKRAM_AGENTS_DIR") or Path(__file__).with_name("specs")
    )
    specs: dict[str, AgentSpec] = {}
    origins: dict[str, Path] = {}
    try:
        for path in sorted(directory.iterdir()):
            if path.suffix != ".toml" or not path.is_file():
                continue
            try:
                with path.open("rb") as source:
                    spec = AgentSpec.model_validate(tomllib.load(source))
            except ValidationError as exc:
                issues = [
                    f"{'.'.join(map(str, error['loc']))}: {error['msg']}"
                    for error in exc.errors(include_input=False, include_url=False)
                ]
                raise AgentSpecError(
                    f"Invalid agent spec {path}\n  " + "\n  ".join(issues)
                ) from exc
            except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
                raise AgentSpecError(f"Invalid agent spec {path}: {exc}") from exc
            if spec.name in origins:
                raise AgentSpecError(
                    f"Duplicate agent {spec.name!r} in {origins[spec.name]} and {path}"
                )
            specs[spec.name] = spec
            origins[spec.name] = path
    except OSError as exc:
        raise AgentSpecError(f"Cannot read agent specs: {exc}") from exc

    if DEFAULT_AGENT not in specs:
        raise AgentSpecError(f"Missing default agent {DEFAULT_AGENT!r} in {directory}")
    return _compose(specs, origins)
