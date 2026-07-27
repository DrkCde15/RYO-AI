from __future__ import annotations

import threading
from typing import Any

_tenant_local = threading.local()


class TenantContext:
    @staticmethod
    def set(tenant_id: str | None) -> None:
        _tenant_local.tenant_id = tenant_id

    @staticmethod
    def get() -> str | None:
        return getattr(_tenant_local, "tenant_id", None)

    @staticmethod
    def clear() -> None:
        _tenant_local.tenant_id = None

    @staticmethod
    def filter_kwargs(**kwargs: Any) -> dict[str, Any]:
        tenant_id = TenantContext.get()
        if tenant_id:
            kwargs["tenant_id"] = tenant_id
        return kwargs

    @staticmethod
    def where_clause(table_prefix: str = "") -> tuple[str, list[str]]:
        tenant_id = TenantContext.get()
        if not tenant_id:
            return "", []
        prefix = f"{table_prefix}." if table_prefix else ""
        return f"AND {prefix}tenant_id = ?", [tenant_id]
