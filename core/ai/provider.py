from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


DEFAULT_PROVIDER_CAPABILITIES: tuple[str, ...] = (
    "chat",
    "code",
    "complete",
    "extract",
    "reasoning",
    "stream",
)

_TASK_ALIASES = {
    "text": "chat",
    "completion": "complete",
    "streaming": "stream",
    "extraction": "extract",
    "extract_json": "extract",
    "code_generation": "code",
    "coding": "code",
}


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
    # Capacidades e roteamento por tarefa (Fase 1.4)
    capabilities: tuple[str, ...] = DEFAULT_PROVIDER_CAPABILITIES
    task_models: dict[str, str] = field(default_factory=dict)
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0
    max_concurrency: int = 8
    retry_base_delay: float = 0.5
    retry_max_delay: float = 8.0


def _normalize_capability_set(raw: Any) -> set[str] | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        values = [part.strip() for part in raw.split(",")]
    else:
        try:
            values = [str(part).strip() for part in raw]
        except TypeError:
            return None
    return {value.lower() for value in values if value}


def provider_capabilities(provider: Any) -> set[str] | None:
    """Retorna o conjunto de capacidades declarado pelo provedor/config.

    ``None`` significa "não declarado", preservando compatibilidade com
    provedores legados/fakes que não possuem ``config.capabilities``.
    """
    config = getattr(provider, "config", None)
    capabilities = getattr(config, "capabilities", None) if config is not None else None
    if capabilities is None:
        capabilities = getattr(provider, "capabilities", None)
    if callable(capabilities):
        try:
            capabilities = capabilities()
        except Exception:
            return None
    return _normalize_capability_set(capabilities)


def provider_supports_task(provider: Any, task: str | None) -> bool:
    """Verifica se o provedor declara suporte à tarefa solicitada."""
    if not task:
        return True
    normalized = str(task).strip().lower()
    if not normalized or normalized == "*":
        return True
    capabilities = provider_capabilities(provider)
    if capabilities is None:
        # Compatibilidade: provedores sem declaração explícita continuam
        # elegíveis (o registry aplica a seleção quando há metadados).
        return True
    if "*" in capabilities or "all" in capabilities:
        return True
    target = _TASK_ALIASES.get(normalized, normalized)
    return target in capabilities


def config_model_for_task(config: Any, task: str | None, default: str = "") -> str:
    task_models = getattr(config, "task_models", None)
    if task and isinstance(task_models, dict):
        normalized = str(task).strip().lower()
        target = _TASK_ALIASES.get(normalized, normalized)
        for key in (target, normalized):
            value = task_models.get(key)
            if value:
                return str(value)
    return default


def provider_model_for_task(provider: Any, task: str | None, default: str = "") -> str:
    config = getattr(provider, "config", None)
    return config_model_for_task(config, task, default)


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
        """Resposta textual para fluxos legados.

        Erros do provedor são propagados como exceção; nunca são convertidos
        em uma resposta textual fingindo sucesso.
        """
        if image is not None:
            return "Image analysis not enabled for this flow."
        result = self.complete(prompt, system_prompt=system_prompt, temperature=temperature)
        return result.content
