"""Unified database schema.

Merges tables from:
  - memory.py (usuarios, sessoes, message_store, logs, smtp_credentials,
                ai_credentials, agent_tasks, agent_steps)
  - database/sqlite/schema.py (roles, permissions, role_permissions,
                user_roles, audit_logs, documents, document_chunks,
                code_analysis, integrations)
"""

from __future__ import annotations

from core.database.connection import get_connection, release_connection

def get_all_tables() -> list[str]:
    return [
        # --- Users & Auth ---
        """
        CREATE TABLE IF NOT EXISTS usuarios (
            username TEXT PRIMARY KEY,
            senha_hash TEXT NOT NULL,
            last_login TEXT,
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sessoes (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            token TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            expires_at TEXT NOT NULL,
            is_valid INTEGER DEFAULT 1,
            FOREIGN KEY (username) REFERENCES usuarios(username)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Chat ---
        """
        CREATE TABLE IF NOT EXISTS message_store (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            message TEXT NOT NULL,
            type TEXT NOT NULL,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES sessoes(id)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Logs ---
        """
        CREATE TABLE IF NOT EXISTS logs (
            id TEXT PRIMARY KEY,
            username TEXT,
            acao TEXT NOT NULL,
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """,
        # --- Credentials (SMTP) ---
        """
        CREATE TABLE IF NOT EXISTS smtp_credentials (
            username TEXT PRIMARY KEY,
            email TEXT NOT NULL,
            senha_b64 TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (username) REFERENCES usuarios(username)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Credentials (AI) ---
        """
        CREATE TABLE IF NOT EXISTS ai_credentials (
            username TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            api_key_secret TEXT NOT NULL,
            model_name TEXT NOT NULL,
            base_url TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (username) REFERENCES usuarios(username)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Agent tasks ---
        """
        CREATE TABLE IF NOT EXISTS agent_tasks (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            objective TEXT NOT NULL,
            status TEXT NOT NULL,
            plan_json TEXT,
            result TEXT,
            error TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (username) REFERENCES usuarios(username)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS agent_steps (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            step_index INTEGER NOT NULL,
            tool_name TEXT NOT NULL,
            tool_args TEXT,
            status TEXT NOT NULL,
            observation TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES agent_tasks(id)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Tool executions (auditoria/segurança do Agent Runtime) ---
        """
        CREATE TABLE IF NOT EXISTS tool_executions (
            execution_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            task_id TEXT DEFAULT '',
            username TEXT NOT NULL,
            step_index INTEGER DEFAULT 0,
            tool_name TEXT NOT NULL,
            args_json TEXT DEFAULT '{}',
            status TEXT DEFAULT 'pending',
            state TEXT DEFAULT 'pending_approval',
            observation TEXT DEFAULT '',
            error TEXT DEFAULT '',
            duration_ms REAL DEFAULT 0,
            idempotency_key TEXT DEFAULT '',
            created_at TEXT,
            finished_at TEXT,
            transitions_json TEXT DEFAULT '[]'
        )
        """,
        # --- Memória compartilhada entre subagentes (escopo por usuário/namespace) ---
        """
        CREATE TABLE IF NOT EXISTS shared_memory_entries (
            username TEXT NOT NULL,
            namespace TEXT NOT NULL,
            entry_key TEXT NOT NULL,
            value_json TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            author TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (username, namespace, entry_key)
        )
        """,
        # --- Checkpoints do supervisor multiagente ---
        """
        CREATE TABLE IF NOT EXISTS agent_checkpoints (
            id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            username TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            label TEXT DEFAULT '',
            state TEXT NOT NULL,
            objective TEXT DEFAULT '',
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        # --- RBAC: Roles ---
        """
        CREATE TABLE IF NOT EXISTS roles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS permissions (
            id TEXT PRIMARY KEY,
            resource TEXT NOT NULL,
            action TEXT NOT NULL,
            description TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(resource, action)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS role_permissions (
            role_id TEXT NOT NULL,
            permission_id TEXT NOT NULL,
            PRIMARY KEY (role_id, permission_id),
            FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE ON UPDATE CASCADE,
            FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS user_roles (
            username TEXT NOT NULL,
            role_id TEXT NOT NULL,
            granted_by TEXT,
            granted_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, role_id),
            FOREIGN KEY (username) REFERENCES usuarios(username) ON DELETE CASCADE ON UPDATE CASCADE,
            FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Audit ---
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id TEXT PRIMARY KEY,
            username TEXT,
            action TEXT NOT NULL,
            resource TEXT,
            resource_id TEXT,
            details TEXT,
            ip_address TEXT,
            status TEXT DEFAULT 'success',
            timestamp TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """,
        # --- Documents & RAG ---
        """
        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            original_name TEXT NOT NULL,
            file_type TEXT NOT NULL,
            file_size INTEGER DEFAULT 0,
            username TEXT NOT NULL,
            department TEXT DEFAULT '',
            uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
            processed INTEGER DEFAULT 0,
            content_hash TEXT DEFAULT '',
            embedding_version TEXT DEFAULT ''
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS document_chunks (
            id TEXT PRIMARY KEY,
            document_id TEXT NOT NULL,
            chunk_index INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Embeddings versionados por chunk (RAG híbrido local) ---
        """
        CREATE TABLE IF NOT EXISTS chunk_embeddings (
            chunk_id TEXT NOT NULL,
            embedding_version TEXT NOT NULL,
            model_name TEXT NOT NULL DEFAULT '',
            dimensions INTEGER NOT NULL DEFAULT 0,
            vector_json TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (chunk_id, embedding_version),
            FOREIGN KEY (chunk_id) REFERENCES document_chunks(id) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Code Analysis ---
        """
        CREATE TABLE IF NOT EXISTS code_analysis (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL,
            language TEXT,
            lines INTEGER DEFAULT 0,
            analysis TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (username) REFERENCES usuarios(username) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Attachments (chat/agent composer) ---
        """
        CREATE TABLE IF NOT EXISTS attachments (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            file_type TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            kind TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            width INTEGER,
            height INTEGER,
            extracted_text TEXT NOT NULL DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """,
        # --- Integrations ---
        """
        CREATE TABLE IF NOT EXISTS integrations (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            service TEXT NOT NULL,
            token_secret TEXT NOT NULL,
            url TEXT,
            is_active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (username) REFERENCES usuarios(username) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Multi-Tenant ---
        """
        CREATE TABLE IF NOT EXISTS tenants (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            is_active INTEGER DEFAULT 1
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS tenant_members (
            username TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            role TEXT DEFAULT 'member',
            invited_at TEXT DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, tenant_id),
            FOREIGN KEY (username) REFERENCES usuarios(username) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id) REFERENCES tenants(id) ON DELETE CASCADE
        )
        """,
        # --- Fase 4: Workflows persistidos (Workflow Builder) ---
        """
        CREATE TABLE IF NOT EXISTS workflows (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            definition_json TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL,
            username TEXT NOT NULL,
            status TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT DEFAULT '',
            duration_ms REAL DEFAULT 0,
            steps_json TEXT DEFAULT '[]',
            context_json TEXT DEFAULT '{}',
            error TEXT DEFAULT '',
            FOREIGN KEY (workflow_id) REFERENCES workflows(id)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
        # --- Fase 4: Marketplace de plugins ---
        """
        CREATE TABLE IF NOT EXISTS plugin_installations (
            plugin_id TEXT PRIMARY KEY,
            version TEXT NOT NULL,
            manifest_json TEXT NOT NULL,
            digest TEXT NOT NULL,
            package_path TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'installed',
            error TEXT DEFAULT '',
            installed_by TEXT NOT NULL,
            installed_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        # --- Fase 4: Scheduler persistente ---
        """
        CREATE TABLE IF NOT EXISTS scheduler_jobs (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            username TEXT NOT NULL,
            job_type TEXT NOT NULL DEFAULT 'workflow',
            payload_json TEXT NOT NULL DEFAULT '{}',
            schedule_kind TEXT NOT NULL,
            cron_expression TEXT DEFAULT '',
            interval_seconds INTEGER DEFAULT 0,
            run_at TEXT DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            next_run_at TEXT NOT NULL,
            last_run_at TEXT DEFAULT '',
            last_status TEXT DEFAULT '',
            last_error TEXT DEFAULT '',
            run_count INTEGER NOT NULL DEFAULT 0,
            failure_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS scheduler_job_runs (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            username TEXT NOT NULL,
            status TEXT NOT NULL,
            scheduled_for TEXT DEFAULT '',
            started_at TEXT NOT NULL,
            finished_at TEXT DEFAULT '',
            duration_ms REAL DEFAULT 0,
            result TEXT DEFAULT '',
            error TEXT DEFAULT '',
            FOREIGN KEY (job_id) REFERENCES scheduler_jobs(id)
                ON DELETE CASCADE ON UPDATE CASCADE
        )
        """,
    ]


def get_all_indexes() -> list[str]:
    return [
        "CREATE INDEX IF NOT EXISTS idx_sessoes_user_valid ON sessoes(username, is_valid)",
        "CREATE INDEX IF NOT EXISTS idx_message_store_session_time ON message_store(session_id, timestamp)",
        "CREATE INDEX IF NOT EXISTS idx_agent_tasks_user_status ON agent_tasks(username, status)",
        "CREATE INDEX IF NOT EXISTS idx_agent_steps_task ON agent_steps(task_id, step_index)",
        "CREATE INDEX IF NOT EXISTS idx_tool_exec_run ON tool_executions(run_id, step_index)",
        "CREATE INDEX IF NOT EXISTS idx_tool_exec_user ON tool_executions(username, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_tool_exec_idem ON tool_executions(idempotency_key)",
        "CREATE INDEX IF NOT EXISTS idx_shared_memory_ns ON shared_memory_entries(username, namespace)",
        "CREATE INDEX IF NOT EXISTS idx_checkpoints_task ON agent_checkpoints(username, task_id, sequence)",
        "CREATE INDEX IF NOT EXISTS idx_checkpoints_run ON agent_checkpoints(run_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_roles_username ON user_roles(username)",
        "CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(username)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_timestamp ON audit_logs(timestamp)",
        "CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(username)",
        "CREATE INDEX IF NOT EXISTS idx_documents_content_hash ON documents(username, content_hash)",
        "CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(document_id)",
        "CREATE INDEX IF NOT EXISTS idx_chunk_embeddings_version ON chunk_embeddings(embedding_version, chunk_id)",
        "CREATE INDEX IF NOT EXISTS idx_attachments_user ON attachments(username, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_code_analysis_user ON code_analysis(username)",
        "CREATE INDEX IF NOT EXISTS idx_code_analysis_created ON code_analysis(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_integrations_user ON integrations(username)",
        "CREATE INDEX IF NOT EXISTS idx_integrations_service ON integrations(service)",
        "CREATE INDEX IF NOT EXISTS idx_tenants_slug ON tenants(slug)",
        "CREATE INDEX IF NOT EXISTS idx_tenant_members_tenant ON tenant_members(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_tenant_members_user ON tenant_members(username)",
        "CREATE INDEX IF NOT EXISTS idx_workflows_user ON workflows(username, updated_at)",
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_workflow ON workflow_runs(workflow_id, started_at)",
        "CREATE INDEX IF NOT EXISTS idx_workflow_runs_user ON workflow_runs(username, started_at)",
        "CREATE INDEX IF NOT EXISTS idx_plugin_installations_status ON plugin_installations(status)",
        "CREATE INDEX IF NOT EXISTS idx_scheduler_jobs_due ON scheduler_jobs(enabled, status, next_run_at)",
        "CREATE INDEX IF NOT EXISTS idx_scheduler_jobs_user ON scheduler_jobs(username, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_scheduler_runs_job ON scheduler_job_runs(job_id, started_at)",
    ]


# Colunas adicionadas após a criação inicial das tabelas. Aplicadas de forma
# idempotente em bancos já existentes (SQLite não tem ADD COLUMN IF NOT EXISTS).
_ADDITIVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("documents", "content_hash", "TEXT DEFAULT ''"),
    ("documents", "embedding_version", "TEXT DEFAULT ''"),
)


def _apply_additive_columns(conn) -> None:
    for table, column, definition in _ADDITIVE_COLUMNS:
        existing = {
            row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def criar_tabelas() -> None:
    conn = get_connection()
    try:
        for stmt in get_all_tables() + get_all_indexes():
            try:
                conn.execute(stmt)
            except Exception:
                # Um índice pode depender de coluna recém-adicionada; as
                # migrações aditivas rodam antes de reaplicar os índices.
                if stmt.lstrip().upper().startswith("CREATE INDEX"):
                    continue
                raise
        _apply_additive_columns(conn)
        for stmt in get_all_indexes():
            if "idx_documents_content_hash" in stmt or "idx_chunk_embeddings" in stmt:
                conn.execute(stmt)
        conn.commit()
    finally:
        release_connection(conn)


def garantir_banco() -> None:
    criar_tabelas()
