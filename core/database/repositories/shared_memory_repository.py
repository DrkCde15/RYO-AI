"""Persistência da memória compartilhada entre agentes.

As chaves são sempre filtradas por ``username`` e ``namespace`` (fail-closed):
um usuário nunca lê, altera ou remove entradas de outro. O upsert incrementa
a versão da entrada de forma atômica no SQLite.
"""

from __future__ import annotations

from typing import Any, Optional

from core.database.repository import BaseRepository


class SharedMemoryRepository(BaseRepository):
    def upsert(
        self,
        *,
        username: str,
        namespace: str,
        key: str,
        value_json: str,
        author: str,
        created_at: str,
        updated_at: str,
    ) -> Optional[dict[str, Any]]:
        query = """
            INSERT INTO shared_memory_entries
                (username, namespace, entry_key, value_json, version, author, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT(username, namespace, entry_key) DO UPDATE SET
                value_json = excluded.value_json,
                version = shared_memory_entries.version + 1,
                author = excluded.author,
                updated_at = excluded.updated_at
        """
        self._execute(
            query,
            (
                username,
                namespace,
                key,
                value_json,
                author,
                created_at,
                updated_at,
            ),
            commit=True,
        )
        return self.get(namespace, key, username)

    def get(
        self, namespace: str, key: str, username: str
    ) -> Optional[dict[str, Any]]:
        row = self.find_one(
            "shared_memory_entries",
            "username = ? AND namespace = ? AND entry_key = ?",
            (username, namespace, key),
        )
        return self._decode(row) if row else None

    def list_namespace(
        self, namespace: str, username: str
    ) -> list[dict[str, Any]]:
        rows = self.find_all(
            "shared_memory_entries",
            "username = ? AND namespace = ?",
            (username, namespace),
            order="entry_key ASC",
        )
        return [self._decode(row) for row in rows]

    def delete(self, namespace: str, key: str, username: str) -> bool:
        existing = self.get(namespace, key, username)
        if existing is None:
            return False
        return self._execute(
            "DELETE FROM shared_memory_entries "
            "WHERE username = ? AND namespace = ? AND entry_key = ?",
            (username, namespace, key),
            commit=True,
        )

    def clear(self, namespace: str, username: str) -> bool:
        existed = self.count(namespace, username) > 0
        self._execute(
            "DELETE FROM shared_memory_entries WHERE username = ? AND namespace = ?",
            (username, namespace),
            commit=True,
        )
        return existed

    def count(self, namespace: str, username: str) -> int:
        return super().count(
            "shared_memory_entries",
            "username = ? AND namespace = ?",
            (username, namespace),
        )

    def list_namespaces(self, username: str) -> list[str]:
        rows = self.find_all(
            "shared_memory_entries",
            "username = ?",
            (username,),
            order="namespace ASC",
        )
        return sorted({row["namespace"] for row in rows})

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        decoded["key"] = decoded.pop("entry_key")
        return decoded
