"""Persistência de instalações do Marketplace de plugins."""

from __future__ import annotations

import json
from typing import Any, Optional

from core.database.repository import BaseRepository


class PluginRepository(BaseRepository):
    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("plugin_installations", {
            "plugin_id": record["plugin_id"],
            "version": record["version"],
            "manifest_json": record["manifest_json"],
            "digest": record["digest"],
            "package_path": record["package_path"],
            "enabled": 1 if record.get("enabled") else 0,
            "status": record.get("status", "installed"),
            "error": record.get("error", ""),
            "installed_by": record["installed_by"],
            "installed_at": record["installed_at"],
            "updated_at": record["updated_at"],
        })
        created = self.get(record["plugin_id"])
        assert created is not None
        return created

    def get(self, plugin_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one(
            "plugin_installations", "plugin_id = ?", (plugin_id,)
        )
        return self._decode(row) if row else None

    def list_all(self) -> list[dict[str, Any]]:
        rows = self.find_all(
            "plugin_installations", order="plugin_id ASC"
        )
        return [self._decode(row) for row in rows]

    def update_state(
        self,
        plugin_id: str,
        *,
        enabled: bool,
        status: str,
        error: str,
        updated_at: str,
    ) -> Optional[dict[str, Any]]:
        self.update(
            "plugin_installations",
            {
                "enabled": 1 if enabled else 0,
                "status": status,
                "error": error,
                "updated_at": updated_at,
            },
            "plugin_id = ?",
            (plugin_id,),
        )
        return self.get(plugin_id)

    def update_manifest(
        self,
        plugin_id: str,
        *,
        version: str,
        manifest_json: str,
        digest: str,
        package_path: str,
        updated_at: str,
    ) -> Optional[dict[str, Any]]:
        self.update(
            "plugin_installations",
            {
                "version": version,
                "manifest_json": manifest_json,
                "digest": digest,
                "package_path": package_path,
                "updated_at": updated_at,
            },
            "plugin_id = ?",
            (plugin_id,),
        )
        return self.get(plugin_id)

    def delete(self, plugin_id: str) -> bool:
        return self._execute(
            "DELETE FROM plugin_installations WHERE plugin_id = ?",
            (plugin_id,),
            commit=True,
        )

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        decoded["enabled"] = bool(decoded.get("enabled"))
        try:
            decoded["manifest"] = json.loads(decoded.get("manifest_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            decoded["manifest"] = {}
        return decoded
