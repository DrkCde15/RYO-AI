from __future__ import annotations

import logging
from typing import Any

from core.integrations.base import BaseIntegration, IntegrationConfig

logger = logging.getLogger(__name__)


class IntegrationRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, type[BaseIntegration]] = {}

    def register(self, service: str, provider: type[BaseIntegration]) -> None:
        self._providers[service] = provider

    def list_services(self) -> list[str]:
        return sorted(self._providers.keys())

    def has(self, service: str) -> bool:
        return service in self._providers

    def create(self, service: str, token: str, url: str = "",
               username: str = "") -> BaseIntegration | None:
        provider_cls = self._providers.get(service)
        if not provider_cls:
            logger.warning("Unknown integration service: %s", service)
            return None
        config = IntegrationConfig(service=service, token=token, url=url, username=username)
        return provider_cls(config)

    def create_from_db(self, service: str, username: str) -> BaseIntegration | None:
        try:
            from core.database.repositories.document_repository import IntegrationRepository
            repo = IntegrationRepository()
            creds = repo.find_active(username, service)
            if not creds:
                logger.warning("No credentials for %s / %s", username, service)
                return None

            from memory import revelar_senha_smtp
            token = revelar_senha_smtp(creds["token_secret"])
            if not token:
                return None

            return self.create(service, token, creds.get("url", ""), username)
        except Exception as e:
            logger.error("Failed to load integration %s for %s: %s", service, username, e)
            return None
