"""Build model clients for the providers supported by Vikram."""

from functools import cache
from typing import Literal

from pydantic_ai.models import Model
from pydantic_ai.models.ollama import OllamaModel
from pydantic_ai.providers.ollama import OllamaProvider

ProviderName = Literal["ollama"]


@cache
def _local_ollama() -> OllamaProvider:
    return OllamaProvider(base_url="http://127.0.0.1:11434/v1", api_key="ollama")


def model_for(provider: ProviderName, tag: str) -> Model:
    if provider != "ollama":
        raise ValueError(f"Unsupported model provider {provider!r}")
    return OllamaModel(tag, provider=_local_ollama())
