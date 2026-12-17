"""Modo desktop (sidecar local) — autenticação e bootstrap do usuário local.

O app Tauri sobe a API em 127.0.0.1 com uma porta dinâmica e um token
efêmero (``RYO_DESKTOP_TOKEN``) passado via variável de ambiente. O token
não é um JWT: middleware o reconhece como identidade local e resolve o
usuário em ``RYO_DESKTOP_USER`` (default ``desktop``).

Fora do modo desktop (variável ausente), nada aqui interfere na API normal.
"""

from __future__ import annotations

import hmac
import logging
import os
import secrets

logger = logging.getLogger(__name__)

DESKTOP_TOKEN_ENV = "RYO_DESKTOP_TOKEN"
DESKTOP_USER_ENV = "RYO_DESKTOP_USER"
DEFAULT_DESKTOP_USER = "desktop"


def get_desktop_token() -> str:
    return os.getenv(DESKTOP_TOKEN_ENV, "").strip()


def is_desktop_mode() -> bool:
    return bool(get_desktop_token())


def get_desktop_username() -> str:
    raw = os.getenv(DESKTOP_USER_ENV, "").strip() or DEFAULT_DESKTOP_USER
    # username simples: evita injetar espaços/caracteres estranhos no banco
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in "-_.")
    return safe or DEFAULT_DESKTOP_USER


def desktop_username_for_token(token: str | None) -> str | None:
    """Retorna o usuário local se *token* for o token efêmero do desktop."""
    expected = get_desktop_token()
    if not expected or not token:
        return None
    if hmac.compare_digest(token, expected):
        return get_desktop_username()
    return None


def ensure_desktop_user() -> str | None:
    """Garante que o usuário local do desktop existe e tem papel admin.

    Chamado no lifespan da API. Idempotente. Só age em modo desktop.
    """
    if not is_desktop_mode():
        return None

    username = get_desktop_username()

    from memory import criar_usuario, verificar_usuario_existe

    if not verificar_usuario_existe(username):
        # senha aleatória: o acesso é feito exclusivamente pelo token do sidecar
        criar_usuario(username, secrets.token_urlsafe(32))
        logger.info("Desktop: usuário local '%s' criado", username)

    try:
        from modules.permissions.rbac import (
            assign_role_to_user,
            get_role_by_name,
            get_user_roles,
        )

        roles = {r["name"] for r in get_user_roles(username)}
        if "admin" not in roles:
            admin = get_role_by_name("admin")
            if admin:
                assign_role_to_user(username, admin["id"], granted_by="desktop")
                logger.info("Desktop: papel admin concedido a '%s'", username)
    except Exception as exc:  # pragma: no cover - resiliência de bootstrap
        logger.warning("Desktop: falha ao garantir papel admin para '%s': %s", username, exc)

    return username
