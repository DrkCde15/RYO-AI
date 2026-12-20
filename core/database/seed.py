"""Dados iniciais canônicos do RYO (papéis, permissões e vínculos).

Antes, `core/database/module.py` e `database/sqlite/migrations.py` semeavam
papéis e permissões, mas **nunca** criavam `role_permissions`. Resultado:
nenhum usuário (nem o admin) tinha permissão em uma instalação limpa.

Este modulo e a fonte unica de verdade. Todos os pontos de entrada (core,
API, CLI, MCP) devem chamar `ensure_seed()`.
"""

from __future__ import annotations

import uuid
from typing import Optional

from core.database.repository import BaseRepository

ROLES: dict[str, str] = {
    "admin": "Administrador com acesso total ao sistema",
    "tech": "Acesso a ferramentas técnicas e desenvolvimento",
    "security": "Acesso a módulos de segurança e auditoria",
    "marketing": "Acesso a documentos e relatórios de marketing",
    "finance": "Acesso a relatórios financeiros",
    "legal": "Acesso a documentos legais e contratos",
    "rh": "Acesso a módulos de recursos humanos",
    "user": "Usuário padrão com permissões básicas",
}

PERMISSIONS: list[tuple[str, str, str]] = [
    ("chat", "send", "Enviar mensagens no chat"),
    ("chat", "read", "Ler histórico do chat"),
    ("agent", "execute", "Executar agente autônomo"),
    ("tools", "list", "Listar ferramentas disponíveis"),
    ("tools", "use", "Usar ferramentas do sistema"),
    ("files", "read", "Ler arquivos"),
    ("files", "write", "Criar/modificar arquivos"),
    ("files", "delete", "Deletar arquivos"),
    ("admin", "users", "Gerenciar usuários"),
    ("admin", "roles", "Gerenciar papéis e permissões"),
    ("admin", "audit", "Visualizar logs de auditoria"),
    ("documents", "upload", "Fazer upload de documentos"),
    ("documents", "read", "Ler documentos"),
    ("documents", "generate", "Gerar documentos"),
    ("documents", "delete", "Deletar documentos"),
    ("rag", "search", "Buscar na base de conhecimento"),
    ("rag", "index", "Indexar documentos"),
    ("integrations", "github", "Acessar integração GitHub"),
    ("integrations", "gitlab", "Acessar integração GitLab"),
    ("integrations", "configure", "Configurar integrações"),
    ("system", "update", "Atualizar sistema"),
    ("system", "config", "Modificar configurações"),
    ("plugins", "read", "Visualizar catálogo e plugins instalados"),
    ("plugins", "manage", "Instalar, ativar, desativar e desinstalar plugins"),
    ("workflows", "read", "Visualizar workflows"),
    ("workflows", "write", "Criar, editar e excluir workflows"),
    ("workflows", "execute", "Executar workflows"),
    ("scheduler", "read", "Visualizar agendamentos e execuções"),
    ("scheduler", "manage", "Criar, editar, executar e remover agendamentos"),
    ("observability", "read", "Consultar traces e métricas"),
]

_ADMIN = {f"{r}:{a}" for r, a, _ in PERMISSIONS}
_TECH = {p for p in _ADMIN if not p.startswith("admin:")}
_SECURITY = {
    "chat:send", "chat:read", "agent:execute", "tools:list", "tools:use",
    "files:read", "admin:audit", "documents:read", "rag:search", "rag:index",
    "plugins:read", "workflows:read", "scheduler:read", "observability:read",
}
_DEPARTMENT = {
    "chat:send", "chat:read", "tools:list", "tools:use", "files:read",
    "documents:upload", "documents:read", "documents:generate",
    "rag:search", "rag:index",
    "plugins:read", "workflows:read", "workflows:write", "workflows:execute",
}
_BASICO = {
    "chat:send", "chat:read", "tools:list", "files:read",
    "documents:read", "rag:search",
    "plugins:read", "workflows:read", "workflows:write", "workflows:execute",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": _ADMIN,
    "tech": _TECH,
    "security": _SECURITY,
    "marketing": _DEPARTMENT,
    "finance": _DEPARTMENT,
    "legal": _DEPARTMENT,
    "rh": _DEPARTMENT,
    "user": _BASICO,
}


def _seed_roles(repo: BaseRepository) -> None:
    for name, description in ROLES.items():
        if repo.count("roles", "name = ?", (name,)):
            continue
        repo.insert("roles", {
            "id": str(uuid.uuid4()), "name": name, "description": description,
        })


def _seed_permissions(repo: BaseRepository) -> None:
    for resource, action, description in PERMISSIONS:
        if repo.count(
            "permissions", "resource = ? AND action = ?", (resource, action)
        ):
            continue
        repo.insert("permissions", {
            "id": str(uuid.uuid4()),
            "resource": resource,
            "action": action,
            "description": description,
        })


def _seed_role_permissions(repo: BaseRepository) -> None:
    for role_name, permissoes in ROLE_PERMISSIONS.items():
        role = repo.find_one("roles", "name = ?", (role_name,))
        if not role:
            continue
        for chave in permissoes:
            resource, action = chave.split(":", 1)
            permission = repo.find_one(
                "permissions", "resource = ? AND action = ?", (resource, action)
            )
            if not permission:
                continue
            if repo.count(
                "role_permissions",
                "role_id = ? AND permission_id = ?",
                (role["id"], permission["id"]),
            ):
                continue
            repo.insert("role_permissions", {
                "role_id": role["id"], "permission_id": permission["id"],
            })


def assign_initial_admin(username: str) -> bool:
    """Dá o papel admin ao primeiro usuário cadastrado no sistema."""
    repo = BaseRepository()
    if repo.count("user_roles") > 0:
        return False
    role = repo.find_one("roles", "name = ?", ("admin",))
    if not role:
        return False
    repo.insert("user_roles", {
        "username": username,
        "role_id": role["id"],
        "granted_by": "system",
    })
    return True


def assign_role_for_new_user(username: str) -> bool:
    """Dá admin ao primeiro usuario e 'user' aos seguintes.

    Sem isso, usuarios comuns nao tinham nenhum papel e, portanto, nenhuma
    permissao — nem mesmo chat:send.
    """
    repo = BaseRepository()
    if repo.count("user_roles") == 0:
        return assign_initial_admin(username)
    papel = repo.find_one("roles", "name = ?", ("user",))
    if not papel:
        return False
    if repo.count("user_roles", "username = ?", (username,)) > 0:
        return False
    repo.insert("user_roles", {
        "username": username,
        "role_id": papel["id"],
        "granted_by": "system",
    })
    return True


def _assign_default_admin(repo: BaseRepository) -> None:
    if repo.count("user_roles") > 0:
        return
    usuarios = repo.find_all("usuarios", order="created_at ASC", limit=1)
    if usuarios:
        assign_initial_admin(usuarios[0]["username"])


def ensure_seed() -> None:
    """Cria o schema e populaca dados iniciais de forma idempotente."""
    from core.database.schema import criar_tabelas

    criar_tabelas()
    repo = BaseRepository()
    _seed_roles(repo)
    _seed_permissions(repo)
    _seed_role_permissions(repo)
    _assign_default_admin(repo)


def role_has_permission(repo: BaseRepository, role_name: str,
                        resource: str, action: str) -> Optional[bool]:
    """Consulta direta para diagnostico/testes; None se o papel nao existe."""
    role = repo.find_one("roles", "name = ?", (role_name,))
    if not role:
        return None
    result = repo.raw_query(
        """SELECT 1 FROM role_permissions rp
           JOIN permissions p ON p.id = rp.permission_id
           WHERE rp.role_id = ? AND p.resource = ? AND p.action = ?
           LIMIT 1""",
        (role["id"], resource, action),
        fetchone=True,
    )
    return result is not None
