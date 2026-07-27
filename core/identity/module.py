from __future__ import annotations

import logging

from core.identity.tenant import TenantContext
from core.module import Module

logger = logging.getLogger(__name__)


class IdentityModule(Module):
    def init(self) -> None:
        self.container.register("tenant_context", TenantContext)
        self.container.register("identity_module", self)
        logger.info("Identity module initialized")

    def start(self) -> None:
        TenantContext.clear()
