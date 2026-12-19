"""Memória compartilhada com escopo por usuário e namespace.

Subagentes do mesmo supervisor compartilham resultados através de um namespace
isolado (normalmente ``task:<task_id>``). Toda operação é filtrada por
``username`` e validada *fail-closed*: namespace/chave inválidos, valores não
JSON ou excesso de tamanho/entradas são rejeitados; nunca há leitura cruzada
entre usuários. A persistência opcional usa SQLite via
``SharedMemoryRepository``.
"""

from __future__ import annotations

import copy
import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from core.agent.errors import SharedMemoryError

MAX_NAMESPACE_LENGTH = 160
MAX_KEY_LENGTH = 128
MAX_VALUE_CHARS = 32_768
MAX_ENTRIES_PER_NAMESPACE = 500

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def task_namespace(task_id: str) -> str:
    """Namespace canônico de um supervisor/tarefa."""
    clean = str(task_id or "").strip()
    if not clean:
        raise SharedMemoryError("task_id vazio para namespace compartilhado.")
    namespace = f"task:{clean}"
    if len(namespace) > MAX_NAMESPACE_LENGTH:
        raise SharedMemoryError("Namespace compartilhado excede o tamanho máximo.")
    return namespace


@dataclass(frozen=True)
class MemoryEntry:
    namespace: str
    key: str
    username: str
    value: Any
    version: int
    author: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "namespace": self.namespace,
            "key": self.key,
            "username": self.username,
            "value": copy.deepcopy(self.value),
            "version": self.version,
            "author": self.author,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class _MemoryBackend:
    """Backend em memória com a mesma semântica do repositório SQLite."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str, str], dict[str, Any]] = {}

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
    ) -> dict[str, Any]:
        ident = (username, namespace, key)
        previous = self._rows.get(ident)
        version = 1 if previous is None else int(previous["version"]) + 1
        row = {
            "username": username,
            "namespace": namespace,
            "key": key,
            "value_json": value_json,
            "version": version,
            "author": author,
            "created_at": previous["created_at"] if previous else created_at,
            "updated_at": updated_at,
        }
        self._rows[ident] = row
        return dict(row)

    def get(self, namespace: str, key: str, username: str) -> dict[str, Any] | None:
        row = self._rows.get((username, namespace, key))
        return dict(row) if row else None

    def list_namespace(self, namespace: str, username: str) -> list[dict[str, Any]]:
        rows = [
            dict(row)
            for (user, ns, _key), row in self._rows.items()
            if user == username and ns == namespace
        ]
        return sorted(rows, key=lambda row: row["key"])

    def delete(self, namespace: str, key: str, username: str) -> bool:
        return self._rows.pop((username, namespace, key), None) is not None

    def clear(self, namespace: str, username: str) -> bool:
        keys = [
            ident
            for ident in self._rows
            if ident[0] == username and ident[1] == namespace
        ]
        for ident in keys:
            self._rows.pop(ident, None)
        return bool(keys)

    def count(self, namespace: str, username: str) -> int:
        return sum(
            1
            for (user, ns, _key) in self._rows
            if user == username and ns == namespace
        )

    def list_namespaces(self, username: str) -> list[str]:
        return sorted({ns for (user, ns, _key) in self._rows if user == username})


class SharedMemoryStore:
    def __init__(
        self,
        repository: Any = None,
        *,
        max_entries_per_namespace: int = MAX_ENTRIES_PER_NAMESPACE,
        max_value_chars: int = MAX_VALUE_CHARS,
    ) -> None:
        self._backend = repository if repository is not None else _MemoryBackend()
        self._max_entries = max(1, int(max_entries_per_namespace))
        self._max_value_chars = max(1, int(max_value_chars))
        self._lock = threading.RLock()

    @staticmethod
    def _validate_username(username: str) -> str:
        value = str(username or "").strip()
        if not value:
            raise SharedMemoryError("Usuário obrigatório para memória compartilhada.")
        return value

    @staticmethod
    def _validate_namespace(namespace: str) -> str:
        value = str(namespace or "").strip()
        if not value or len(value) > MAX_NAMESPACE_LENGTH:
            raise SharedMemoryError(
                "Namespace inválido (vazio ou acima do limite de "
                f"{MAX_NAMESPACE_LENGTH} caracteres)."
            )
        if not _IDENTIFIER_RE.match(value):
            raise SharedMemoryError(
                "Namespace contém caracteres não permitidos; use letras, "
                "números, '_', '-', '.' ou ':'."
            )
        return value

    @staticmethod
    def _validate_key(key: str) -> str:
        value = str(key or "").strip()
        if not value or len(value) > MAX_KEY_LENGTH:
            raise SharedMemoryError(
                "Chave inválida (vazia ou acima do limite de "
                f"{MAX_KEY_LENGTH} caracteres)."
            )
        if not _IDENTIFIER_RE.match(value):
            raise SharedMemoryError(
                "Chave contém caracteres não permitidos; use letras, números, "
                "'_', '-', '.' ou ':'."
            )
        return value

    def _encode_value(self, value: Any) -> str:
        try:
            encoded = json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise SharedMemoryError(
                f"Valor da memória compartilhada não é JSON válido: {exc}"
            ) from exc
        if len(encoded) > self._max_value_chars:
            raise SharedMemoryError(
                "Valor excede o limite de "
                f"{self._max_value_chars} caracteres da memória compartilhada."
            )
        return encoded

    @staticmethod
    def _to_entry(row: dict[str, Any]) -> MemoryEntry:
        try:
            value = json.loads(row["value_json"])
        except (KeyError, json.JSONDecodeError, TypeError) as exc:
            raise SharedMemoryError("Entrada corrompida na memória compartilhada.") from exc
        return MemoryEntry(
            namespace=row["namespace"],
            key=row["key"],
            username=row["username"],
            value=value,
            version=int(row.get("version", 1)),
            author=row.get("author", "") or "",
            created_at=row.get("created_at", "") or "",
            updated_at=row.get("updated_at", "") or "",
        )

    def set(
        self,
        namespace: str,
        key: str,
        value: Any,
        *,
        username: str,
        author: str = "",
    ) -> MemoryEntry:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        clean_key = self._validate_key(key)
        encoded = self._encode_value(value)
        now = _now()
        with self._lock:
            existing = self._backend.get(ns, clean_key, user)
            if existing is None:
                count = int(self._backend.count(ns, user))
                if count >= self._max_entries:
                    raise SharedMemoryError(
                        "Limite de entradas do namespace atingido "
                        f"({self._max_entries})."
                    )
            row = self._backend.upsert(
                username=user,
                namespace=ns,
                key=clean_key,
                value_json=encoded,
                author=str(author or ""),
                created_at=now,
                updated_at=now,
            )
        return self._to_entry(row)

    def get(self, namespace: str, key: str, *, username: str) -> MemoryEntry | None:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        clean_key = self._validate_key(key)
        with self._lock:
            row = self._backend.get(ns, clean_key, user)
        return self._to_entry(row) if row else None

    def list(self, namespace: str, *, username: str) -> list[MemoryEntry]:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        with self._lock:
            rows = self._backend.list_namespace(ns, user)
        return [self._to_entry(row) for row in rows]

    def delete(self, namespace: str, key: str, *, username: str) -> bool:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        clean_key = self._validate_key(key)
        with self._lock:
            return bool(self._backend.delete(ns, clean_key, user))

    def clear(self, namespace: str, *, username: str) -> bool:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        with self._lock:
            return bool(self._backend.clear(ns, user))

    def count(self, namespace: str, *, username: str) -> int:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        with self._lock:
            return int(self._backend.count(ns, user))

    def list_namespaces(self, *, username: str) -> list[str]:
        user = self._validate_username(username)
        with self._lock:
            return sorted(self._backend.list_namespaces(user))

    def snapshot(self, namespace: str, *, username: str) -> dict[str, Any]:
        ns = self._validate_namespace(namespace)
        entries = self.list(ns, username=username)
        return {
            "version": 1,
            "namespace": ns,
            "entries": {entry.key: copy.deepcopy(entry.value) for entry in entries},
        }

    def restore(
        self,
        namespace: str,
        snapshot: dict[str, Any],
        *,
        username: str,
    ) -> int:
        user = self._validate_username(username)
        ns = self._validate_namespace(namespace)
        if not isinstance(snapshot, dict):
            raise SharedMemoryError("Snapshot de memória compartilhada inválido.")
        raw_entries = snapshot.get("entries", {})
        if not isinstance(raw_entries, dict):
            raise SharedMemoryError("Snapshot de memória deve conter 'entries' como objeto.")
        if len(raw_entries) > self._max_entries:
            raise SharedMemoryError(
                "Snapshot excede o limite de entradas do namespace "
                f"({self._max_entries})."
            )
        validated: list[tuple[str, Any, str]] = []
        for raw_key, value in raw_entries.items():
            clean_key = self._validate_key(raw_key)
            encoded = self._encode_value(value)
            validated.append((clean_key, copy.deepcopy(value), encoded))
        now = _now()
        with self._lock:
            self._backend.clear(ns, user)
            for clean_key, _value, encoded in validated:
                self._backend.upsert(
                    username=user,
                    namespace=ns,
                    key=clean_key,
                    value_json=encoded,
                    author="checkpoint",
                    created_at=now,
                    updated_at=now,
                )
        return len(validated)


def format_shared_context(
    entries: list[MemoryEntry], *, max_chars: int = 4000
) -> str:
    """Formata entradas para inclusão controlada nos prompts dos agentes."""
    if not entries or max_chars <= 0:
        return ""
    lines: list[str] = []
    used = 0
    for entry in sorted(entries, key=lambda item: item.key):
        if isinstance(entry.value, str):
            rendered = entry.value
        else:
            rendered = json.dumps(entry.value, ensure_ascii=False, sort_keys=True)
        rendered = rendered.replace("\r", " ").replace("\n", " ").strip()
        if len(rendered) > 600:
            rendered = rendered[:597] + "..."
        line = f"- {entry.key}: {rendered}"
        if used + len(line) + 1 > max_chars:
            lines.append("- ... (contexto truncado por limite de caracteres)")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)
