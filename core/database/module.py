"""Database module — manages schema, migrations, and registers repositories.

Integrates with the Core lifecycle:
  init()   → create tables, run migrations, register repositories
  start()  → verify connection is alive
  stop()   → nothing to clean up (sqlite closes automatically)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from core.module import Module

if TYPE_CHECKING:
    from core.container import Container

logger = logging.getLogger(__name__)


class DatabaseModule(Module):
    """Manages the database lifecycle and provides repository access.

    After init(), repositories are available via the container:
      container.resolve("user_repository")
      container.resolve("permission_repository")
      etc.
    """

    def init(self) -> None:
        from core.database.connection import get_connection, release_connection
        from core.database.schema import criar_tabelas

        criar_tabelas()
        self._run_migrations()
        self._register_repositories()

        logger.info("Database schema ready, repositories registered")

    def start(self) -> None:
        from core.database.connection import get_connection, release_connection

        conn = get_connection()
        try:
            conn.execute("SELECT 1")
            logger.debug("Database connection verified")
        finally:
            release_connection(conn)

    def _run_migrations(self) -> None:
        from core.database.seed import ensure_seed

        ensure_seed()

    def _register_repositories(self) -> None:
        from core.database.repositories.user_repository import (
            UserRepository, SessionRepository, MessageRepository, LogRepository,
            AgentTaskRepository,
        )
        from core.database.repositories.permission_repository import (
            RoleRepository, PermissionRepository, UserRoleRepository,
        )
        from core.database.repositories.audit_repository import AuditRepository
        from core.database.repositories.tool_execution_repository import (
            ToolExecutionRepository,
        )
        from core.database.repositories.shared_memory_repository import (
            SharedMemoryRepository,
        )
        from core.database.repositories.checkpoint_repository import (
            CheckpointRepository,
        )
        from core.database.repositories.document_repository import (
            DocumentRepository, DocumentChunkRepository,
            CodeAnalysisRepository, IntegrationRepository,
        )
        from core.database.repositories.plugin_repository import PluginRepository
        from core.database.repositories.workflow_repository import (
            WorkflowRepository, WorkflowRunRepository,
        )
        from core.database.repositories.scheduler_repository import (
            SchedulerRepository,
        )

        regs = {
            "user_repository": UserRepository,
            "session_repository": SessionRepository,
            "message_repository": MessageRepository,
            "log_repository": LogRepository,
            "role_repository": RoleRepository,
            "permission_repository": PermissionRepository,
            "user_role_repository": UserRoleRepository,
            "audit_repository": AuditRepository,
            "document_repository": DocumentRepository,
            "document_chunk_repository": DocumentChunkRepository,
            "code_analysis_repository": CodeAnalysisRepository,
            "integration_repository": IntegrationRepository,
            "agent_task_repository": AgentTaskRepository,
            "tool_execution_repository": ToolExecutionRepository,
            "shared_memory_repository": SharedMemoryRepository,
            "checkpoint_repository": CheckpointRepository,
            "workflow_repository": WorkflowRepository,
            "workflow_run_repository": WorkflowRunRepository,
            "plugin_repository": PluginRepository,
            "scheduler_repository": SchedulerRepository,
        }
        for name, cls in regs.items():
            self.container.register(name, cls())
