from __future__ import annotations

import logging

from core.integrations.github import GitHubIntegration, GitLabIntegration
from core.integrations.registry import IntegrationRegistry
from core.module import Module

logger = logging.getLogger(__name__)


class IntegrationModule(Module):
    def init(self) -> None:
        self._registry = IntegrationRegistry()
        self._registry.register("github", GitHubIntegration)
        self._registry.register("gitlab", GitLabIntegration)

        self.container.register("integration_registry", self._registry)
        self.container.register("integration_module", self)
        logger.info("Integration module initialized with: %s", self._registry.list_services())

    def configure_from_db(self, username: str, service: str) -> bool:
        integration = self._registry.create_from_db(service, username)
        return integration is not None
