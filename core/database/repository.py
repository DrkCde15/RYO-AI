"""Base repository with common CRUD operations.

Eliminates the duplicated _executar() pattern found in
modules/permissions/rbac.py, modules/audit/logger.py,
modules/rag/processor.py, and memory.py.
"""

from __future__ import annotations

from typing import Any, Optional

from core.database.connection import get_connection, release_connection


class BaseRepository:
    """Generic repository with common database operations.

    Each subclass represents a table or domain aggregate.
    """

    def _execute(
        self,
        query: str,
        params: Optional[tuple[Any, ...]] = None,
        *,
        fetch: bool = False,
        fetchone: bool = False,
        commit: bool = False,
    ) -> Any:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            if commit:
                conn.commit()
                return True
            if fetchone:
                row = cursor.fetchone()
                return dict(row) if row else None
            if fetch:
                return [dict(r) for r in cursor.fetchall()]
            return True
        finally:
            release_connection(conn)

    def insert(self, table: str, data: dict[str, Any]) -> bool:
        columns = ", ".join(data.keys())
        placeholders = ", ".join("?" for _ in data)
        query = f"INSERT INTO {table} ({columns}) VALUES ({placeholders})"
        return self._execute(query, tuple(data.values()), commit=True)

    def update(self, table: str, data: dict[str, Any], where: str, where_params: tuple[Any, ...] = ()) -> bool:
        set_clause = ", ".join(f"{k} = ?" for k in data)
        query = f"UPDATE {table} SET {set_clause} WHERE {where}"
        return self._execute(query, tuple(data.values()) + where_params, commit=True)

    def delete(self, table: str, where: str, params: tuple[Any, ...] = ()) -> bool:
        query = f"DELETE FROM {table} WHERE {where}"
        return self._execute(query, params, commit=True)

    def find_one(self, table: str, where: str, params: tuple[Any, ...] = ()) -> Optional[dict]:
        query = f"SELECT * FROM {table} WHERE {where} LIMIT 1"
        return self._execute(query, params, fetchone=True)

    def find_all(self, table: str, where: str = "1=1", params: tuple[Any, ...] = (),
                 order: str = "", limit: int = 0) -> list[dict]:
        query = f"SELECT * FROM {table} WHERE {where}"
        if order:
            query += f" ORDER BY {order}"
        if limit:
            query += f" LIMIT {limit}"
        return self._execute(query, params, fetch=True)

    def count(self, table: str, where: str = "1=1", params: tuple[Any, ...] = ()) -> int:
        query = f"SELECT COUNT(*) as cnt FROM {table} WHERE {where}"
        result = self._execute(query, params, fetchone=True)
        return result["cnt"] if result else 0

    def exists(self, table: str, where: str, params: tuple[Any, ...] = ()) -> bool:
        return self.count(table, where, params) > 0

    def raw_query(self, query: str, params: tuple[Any, ...] = (),
                  fetch: bool = False, fetchone: bool = False, commit: bool = False) -> Any:
        return self._execute(query, params, fetch=fetch, fetchone=fetchone, commit=commit)
