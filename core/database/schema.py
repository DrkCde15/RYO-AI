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
            processed INTEGER DEFAULT 0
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
    ]


def get_all_indexes() -> list[str]:
    return [
        "CREATE INDEX IF NOT EXISTS idx_sessoes_user_valid ON sessoes(username, is_valid)",
        "CREATE INDEX IF NOT EXISTS idx_message_store_session_time ON message_store(session_id, timestamp)",
        "CREATE INDEX IF NOT EXISTS idx_agent_tasks_user_status ON agent_tasks(username, status)",
        "CREATE INDEX IF NOT EXISTS idx_agent_steps_task ON agent_steps(task_id, step_index)",
        "CREATE INDEX IF NOT EXISTS idx_user_roles_username ON user_roles(username)",
        "CREATE INDEX IF NOT EXISTS idx_role_permissions_role ON role_permissions(role_id)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_user ON audit_logs(username)",
        "CREATE INDEX IF NOT EXISTS idx_audit_logs_timestamp ON audit_logs(timestamp)",
        "CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(username)",
        "CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(document_id)",
        "CREATE INDEX IF NOT EXISTS idx_code_analysis_user ON code_analysis(username)",
        "CREATE INDEX IF NOT EXISTS idx_code_analysis_created ON code_analysis(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_integrations_user ON integrations(username)",
        "CREATE INDEX IF NOT EXISTS idx_integrations_service ON integrations(service)",
        "CREATE INDEX IF NOT EXISTS idx_tenants_slug ON tenants(slug)",
        "CREATE INDEX IF NOT EXISTS idx_tenant_members_tenant ON tenant_members(tenant_id)",
        "CREATE INDEX IF NOT EXISTS idx_tenant_members_user ON tenant_members(username)",
    ]


def criar_tabelas() -> None:
    conn = get_connection()
    try:
        for stmt in get_all_tables() + get_all_indexes():
            conn.execute(stmt)
        conn.commit()
    finally:
        release_connection(conn)


def garantir_banco() -> None:
    criar_tabelas()
