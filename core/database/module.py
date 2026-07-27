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
        self._migrate_documents_department()
        self._seed_roles()
        self._seed_permissions()
        self._assign_default_admin()

    def _migrate_documents_department(self) -> None:
        from core.database.connection import get_connection, release_connection

        conn = get_connection()
        try:
            conn.execute("ALTER TABLE documents ADD COLUMN department TEXT DEFAULT ''")
        except Exception:
            pass
        finally:
            release_connection(conn)

    def _seed_roles(self) -> None:
        from core.database.repository import BaseRepository

        repo = BaseRepository()
        if repo.count("roles") > 0:
            return

        roles = [
            ("admin", "Administrador com acesso total ao sistema"),
            ("tech", "Acesso a ferramentas técnicas e desenvolvimento"),
            ("security", "Acesso a módulos de segurança e auditoria"),
            ("marketing", "Acesso a documentos e relatórios de marketing"),
            ("finance", "Acesso a relatórios financeiros"),
            ("legal", "Acesso a documentos legais e contratos"),
            ("rh", "Acesso a módulos de recursos humanos"),
            ("user", "Usuário padrão com permissões básicas"),
        ]
        import uuid

        for name, desc in roles:
            repo.insert("roles", {"id": str(uuid.uuid4()), "name": name, "description": desc})

    def _seed_permissions(self) -> None:
        from core.database.repository import BaseRepository

        repo = BaseRepository()
        if repo.count("permissions") > 0:
            return

        permissions = [
            ("chat", "send"), ("chat", "read"),
            ("agent", "execute"),
            ("tools", "list"), ("tools", "use"),
            ("files", "read"), ("files", "write"), ("files", "delete"),
            ("admin", "users"), ("admin", "roles"), ("admin", "audit"),
            ("documents", "upload"), ("documents", "read"),
            ("documents", "generate"), ("documents", "delete"),
            ("rag", "search"), ("rag", "index"),
            ("integrations", "github"), ("integrations", "gitlab"),
            ("integrations", "configure"),
            ("system", "update"), ("system", "config"),
        ]
        import uuid

        for resource, action in permissions:
            repo.insert("permissions", {
                "id": str(uuid.uuid4()),
                "resource": resource,
                "action": action,
                "description": "",
            })

    def _assign_default_admin(self) -> None:
        from core.database.repository import BaseRepository
        from core.database.connection import get_database_path
        from pathlib import Path

        if get_database_path() == ":memory:":
            return
        if not Path(get_database_path()).exists():
            return

        repo = BaseRepository()
        admin_role = repo.find_one("roles", "name = ?", ("admin",))
        if not admin_role:
            return

        if repo.count("user_roles") > 0:
            return

        users = repo.find_all("usuarios", order="created_at ASC", limit=1)
        first_user = users[0] if users else None
        if first_user:
            repo.insert("user_roles", {
                "username": first_user["username"],
                "role_id": admin_role["id"],
                "granted_by": "system",
            })

    def _register_repositories(self) -> None:
        from core.database.repositories.user_repository import (
            UserRepository, SessionRepository, MessageRepository, LogRepository,
            AgentTaskRepository,
        )
        from core.database.repositories.permission_repository import (
            RoleRepository, PermissionRepository, UserRoleRepository,
        )
        from core.database.repositories.audit_repository import AuditRepository
        from core.database.repositories.document_repository import (
            DocumentRepository, DocumentChunkRepository,
            CodeAnalysisRepository, IntegrationRepository,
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
        }
        for name, cls in regs.items():
            self.container.register(name, cls())
