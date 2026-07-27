from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from core.ai.openai_compatible import OpenAICompatibleProvider
from core.ai.provider import BaseProvider, ProviderConfig
from core.exceptions import AIProviderNotFoundError

if TYPE_CHECKING:
    from core.config import Settings

logger = logging.getLogger(__name__)


_DEFAULT_PROVIDERS: dict[str, ProviderConfig] = {
    "groq": ProviderConfig(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        default_model="groq/compound-mini",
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
                        base_url: str | None = None) -> BaseProvider:
        config = self._provider_configs.get(name)
        if not config:
            raise AIProviderNotFoundError(f"Unknown AI provider: {name}")
        cfg = config
        if base_url:
            cfg = ProviderConfig(
                name=cfg.name,
                base_url=base_url,
                default_model=cfg.default_model,
                api_key_env=cfg.api_key_env,
                timeout=cfg.timeout,
                max_retries=cfg.max_retries,
                rate_limit_rpm=cfg.rate_limit_rpm,
            )
        return OpenAICompatibleProvider(cfg, api_key, model_name or cfg.default_model)

    def create_from_env(self, name: str | None = None) -> BaseProvider | None:
        import os

        provider_name = name or self._settings.ai_provider
        config = self._provider_configs.get(provider_name)
        if not config:
            return None

        api_key = os.getenv(config.api_key_env) or ""
        if not api_key:
            api_key = os.getenv("API_KEY") or ""

        if not api_key:
            return None

        model_name = self._settings.model_name or config.default_model
        base_url = getattr(self._settings, f"{provider_name}_base_url", "") or config.base_url
        return self.create_provider(provider_name, api_key, model_name, base_url)

    def resolve(self, username: str | None = None,
                task: str = "chat") -> BaseProvider | None:
        if username:
            user_provider = self._create_from_user_credentials(username)
            if user_provider:
                return user_provider
        return self.create_from_env()

    def _create_from_user_credentials(self, username: str) -> BaseProvider | None:
        try:
            from memory import obter_credenciais_ia
            creds = obter_credenciais_ia(username)
            if creds:
                return self.create_provider(
                    creds["provider"],
                    creds["api_key"],
                    creds["model_name"],
                    creds["base_url"],
                )
        except Exception:
            logger.warning("Failed to load user credentials for %s", username)
        return None
