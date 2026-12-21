from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from core.ai.openai_compatible import OpenAICompatibleProvider
from core.ai.provider import (
    BaseProvider,
    ProviderConfig,
    config_model_for_task,
    provider_supports_task,
)
from core.exceptions import AIProviderNotFoundError

if TYPE_CHECKING:
    from core.config import Settings

logger = logging.getLogger(__name__)


_DEFAULT_PROVIDERS: dict[str, ProviderConfig] = {
    "groq": ProviderConfig(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="openai/gpt-oss-120b",
        api_key_env="API_GROQ",
        rate_limit_rpm=30,
    ),
    "openai": ProviderConfig(
        name="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        api_key_env="OPENAI_API_KEY",
        rate_limit_rpm=500,
    ),
    "openrouter": ProviderConfig(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="openai/gpt-4o-mini",
        api_key_env="OPENROUTER_API_KEY",
        rate_limit_rpm=200,
    ),
    "custom": ProviderConfig(
        name="custom",
        base_url="",
        default_model="",
        api_key_env="API_KEY",
        rate_limit_rpm=60,
    ),
}


def _provider_identity(provider: BaseProvider) -> tuple[str, str, str]:
    config = getattr(provider, "config", None)
    name = str(getattr(config, "name", "") or type(provider).__name__)
    model = str(
        getattr(provider, "model_name", "")
        or getattr(config, "default_model", "")
        or ""
    )
    base_url = str(getattr(config, "base_url", "") or "")
    return (name, model, base_url)


class ProviderRegistry:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._provider_configs: dict[str, ProviderConfig] = dict(_DEFAULT_PROVIDERS)

    def register_provider(self, config: ProviderConfig) -> None:
        self._provider_configs[config.name] = config

    def get_config(self, name: str) -> ProviderConfig | None:
        return self._provider_configs.get(name)

    def list_providers(self) -> list[str]:
        return list(self._provider_configs.keys())

    def create_provider(self, name: str, api_key: str,
                        model_name: str | None = None,
                        base_url: str | None = None,
                        *,
                        task: str | None = None) -> BaseProvider:
        config = self._provider_configs.get(name)
        if not config:
            raise AIProviderNotFoundError(f"Unknown AI provider: {name}")
        cfg = config
        if base_url:
            cfg = replace(cfg, base_url=base_url)
        selected_model = model_name
        if not selected_model and task:
            selected_model = config_model_for_task(cfg, task, "")
        selected_model = selected_model or cfg.default_model
        return OpenAICompatibleProvider(cfg, api_key, selected_model)

    def create_from_env(self, name: str | None = None,
                        task: str = "chat") -> BaseProvider | None:
        settings = self._settings
        primary_name = (
            getattr(settings, "ai_provider", "") or "groq"
        ).strip().lower()
        provider_name = (name or primary_name).strip().lower()
        config = self._provider_configs.get(provider_name)
        if not config:
            return None

        api_key = ""
        if config.api_key_env:
            api_key = (os.getenv(config.api_key_env) or "").strip()
        if not api_key:
            api_key = (os.getenv("API_KEY") or "").strip()
        if not api_key:
            return None

        base_url = (
            getattr(settings, f"{provider_name}_base_url", "") or config.base_url
        )
        if not base_url:
            return None

        model_name = ""
        if provider_name == primary_name:
            model_name = getattr(settings, "model_name", "") or ""
        if task:
            task_model = config_model_for_task(config, task, "")
            if task_model:
                model_name = task_model
        if not model_name:
            model_name = config.default_model
        return self.create_provider(provider_name, api_key, model_name, base_url)

    def resolve(self, username: str | None = None,
                task: str = "chat") -> BaseProvider | None:
        candidates = self.resolve_candidates(username=username, task=task)
        return candidates[0] if candidates else None

    def _build_candidates(self, username: str | None, task: str) -> list[BaseProvider]:
        settings = self._settings
        candidates: list[BaseProvider] = []
        seen: set[tuple[str, str, str]] = set()
        tried_names: set[str] = set()

        def add(provider: BaseProvider | None, *, source: str = "") -> None:
            if provider is None:
                return
            if not provider_supports_task(provider, task):
                config = getattr(provider, "config", None)
                logger.info(
                    "Provider %s ignorado para tarefa %s (capacidades=%s, origem=%s)",
                    getattr(config, "name", type(provider).__name__),
                    task,
                    getattr(config, "capabilities", None),
                    source,
                )
                return
            identity = _provider_identity(provider)
            if identity in seen:
                return
            seen.add(identity)
            candidates.append(provider)

        if username:
            add(self._create_from_user_credentials(username, task=task), source="user")

        primary_name = (
            getattr(settings, "ai_provider", "") or "groq"
        ).strip().lower()
        tried_names.add(primary_name)
        add(self.create_from_env(primary_name, task=task), source="env-primary")

        fallback_raw = (
            getattr(settings, "fallback_provider", "")
            or os.getenv("FALLBACK_PROVIDER", "")
            or ""
        )
        fallback_names = [
            part.strip().lower()
            for part in re.split(r"[,;\s]+", str(fallback_raw))
            if part.strip()
        ]
        for name in fallback_names:
            if name in tried_names:
                continue
            tried_names.add(name)
            add(self.create_from_env(name, task=task), source="env-fallback")

        # Outros provedores com credenciais disponíveis entram apenas como
        # fallback adicional; nunca antes do provedor configurado.
        for name in self._provider_configs.keys():
            if name in tried_names:
                continue
            add(self.create_from_env(name, task=task), source="env-additional")

        return candidates

    def resolve_candidates(self, username: str | None = None,
                           task: str = "chat") -> list[BaseProvider]:
        """Lista provedores elegíveis em ordem de preferência.

        Respeita credenciais do usuário, provedor configurado, fallback
        explícito e capacidades declaradas por tarefa.
        """
        return self._build_candidates(username, task)

    def resolve_fallbacks(self, username: str | None = None,
                          task: str = "chat") -> list[BaseProvider]:
        candidates = self.resolve_candidates(username=username, task=task)
        return candidates[1:]

    def _create_from_user_credentials(self, username: str,
                                      task: str = "chat") -> BaseProvider | None:
        try:
            from memory import obter_credenciais_ia
            creds = obter_credenciais_ia(username)
            if creds:
                return self.create_provider(
                    creds["provider"],
                    creds["api_key"],
                    creds.get("model_name") or None,
                    creds.get("base_url") or None,
                    task=task,
                )
        except Exception:
            logger.warning("Failed to load user credentials for %s", username)
        return None
