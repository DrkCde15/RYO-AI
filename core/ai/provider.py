from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ChatMessage:
    role: str
    content: str


@dataclass
class AIResponse:
    content: str
    provider: str
    model: str
    usage: dict[str, int] | None = None
    raw: dict[str, Any] | None = None


@dataclass
class ProviderConfig:
    name: str
    base_url: str
    default_model: str
    api_key_env: str = ""
    timeout: int = 30
    max_retries: int = 3
    rate_limit_rpm: int = 60


class BaseProvider(ABC):
    def __init__(self, config: ProviderConfig, api_key: str, model_name: str = "") -> None:
        self.config = config
        self.api_key = api_key
        self.model_name = model_name or config.default_model

    @abstractmethod
    def chat(self, messages: list[ChatMessage], system_prompt: str | None = None,
             temperature: float = 0.4, max_tokens: int | None = None) -> AIResponse:
        ...

    @abstractmethod
    def complete(self, prompt: str, system_prompt: str | None = None,
                 temperature: float = 0.4) -> AIResponse:
        ...

    def stream_chat(self, messages: list[ChatMessage], system_prompt: str | None = None,
                    temperature: float = 0.4, max_tokens: int | None = None):
        """Gera a resposta em chunks. Fallback: delega para chat() sem streaming."""
        yield self.chat(
            messages,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        ).content

    @abstractmethod
    def health_check(self) -> bool:
        ...

    def get_response(self, prompt: str, image: Any = None,
                     system_prompt: str | None = None,
                     temperature: float = 0.4) -> str:
        if image is not None:
            return "Image analysis not enabled for this flow."
        try:
            result = self.complete(prompt, system_prompt=system_prompt, temperature=temperature)
            return result.content
        except Exception:
            return "AI provider error."
