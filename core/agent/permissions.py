"""Política de autorização de ferramentas por usuário.

A política é *fail closed*:

- ferramenta sem ``permissions`` não exige permissão RBAC específica (mas
  continua sujeita a risco/aprovação);
- ferramenta com ``permissions`` exige que o usuário possua **todas** as
  permissões listadas (formato ``"recurso:acao"``);
- se não for possível consultar o RBAC, a execução é negada.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from core.agent.tool import ToolSpec

PermissionChecker = Callable[[str, str, str], bool]
AdminChecker = Callable[[str], bool]


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str = ""


def _default_permission_checker(username: str, resource: str, action: str) -> bool:
    from modules.permissions.rbac import user_has_permission

    return bool(user_has_permission(username, resource, action))


def _default_admin_checker(username: str) -> bool:
    from modules.permissions.rbac import is_admin

    return bool(is_admin(username))


class ToolPermissionPolicy:
    """Avalia permissões RBAC e decide se a ferramenta pode rodar."""

    def __init__(
        self,
        permission_checker: PermissionChecker | None = None,
        admin_checker: AdminChecker | None = None,
        allow_admin: bool = True,
    ) -> None:
        self._checker = permission_checker or _default_permission_checker
        self._admin_checker = admin_checker or _default_admin_checker
        self._allow_admin = allow_admin

    def check(
        self,
        spec: ToolSpec,
        username: str,
        granted: frozenset[str] | None = None,
    ) -> PermissionDecision:
        if not spec.permissions:
            return PermissionDecision(True)

        if not username:
            return PermissionDecision(False, "Usuário não autenticado.")

        if granted is not None:
            if "*" in granted:
                return PermissionDecision(True)
            missing = [p for p in spec.permissions if p not in granted]
            if missing:
                return PermissionDecision(
                    False,
                    "Permissões ausentes: " + ", ".join(sorted(missing)),
                )
            return PermissionDecision(True)

        # Administradores podem operar qualquer ferramenta registrada no core.
        if self._allow_admin:
            try:
                if self._admin_checker(username):
                    return PermissionDecision(True)
            except Exception:
                # Fail closed: se não dá para confirmar admin, segue para a
                # checagem granular (que também será negada se o RBAC falhar).
                pass

        try:
            missing = [
                key
                for key in spec.permissions
                if not self._checker(username, *key.split(":", 1))
            ]
        except Exception as exc:
            return PermissionDecision(False, f"Falha ao verificar permissões: {exc}")

        if missing:
            return PermissionDecision(
                False, "Permissões ausentes: " + ", ".join(sorted(missing))
            )
        return PermissionDecision(True)
