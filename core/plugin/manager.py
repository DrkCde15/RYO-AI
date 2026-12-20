"""Gerenciador de plugins: catálogo, instalação, ativação e isolamento.

Regras de segurança:

- instalar/ativar código exige ``allow_code=True`` (opt-in explícito);
- o pacote é copiado para o diretório gerenciado, nunca executado de um
  caminho arbitrário informado pelo cliente;
- digest é recalculado na cópia e novamente antes de cada ativação;
- ferramentas/handlers registrados por um plugin são removidos ao desativar;
- falhas de ativação fazem rollback dos registros do contexto.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.agent.registry import ToolRegistry
from core.database.repositories.plugin_repository import PluginRepository
from core.events import Event, EventBus, Events
from core.plugin.errors import (
    PluginCompatibilityError,
    PluginError,
    PluginLoadError,
    PluginNotFoundError,
    PluginSecurityError,
    PluginStateError,
)
from core.plugin.loader import PluginLoader, PluginPackage, inspect_package
from core.plugin.manifest import (
    ensure_compatible,
    list_package_files,
)
from core.plugin.marketplace import Marketplace, MarketplaceEntry
from core.plugin.sdk import PluginContext, RYOPlugin

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class _ActivePlugin:
    plugin_id: str
    version: str
    plugin: RYOPlugin
    context: PluginContext


class PluginManager:
    def __init__(
        self,
        *,
        repository: PluginRepository | None,
        marketplace: Marketplace,
        tool_registry: ToolRegistry,
        event_bus: EventBus | None = None,
        installed_root: Path,
        allow_code: bool = False,
        telemetry: Any | None = None,
    ) -> None:
        self._repository = repository
        self._marketplace = marketplace
        self._registry = tool_registry
        self._event_bus = event_bus
        self._installed_root = Path(installed_root).resolve()
        self._loader = PluginLoader(allow_code=allow_code)
        self._telemetry = telemetry
        self._active: dict[str, _ActivePlugin] = {}
        self._lock = threading.RLock()

    @property
    def marketplace(self) -> Marketplace:
        return self._marketplace

    @property
    def installed_root(self) -> Path:
        return self._installed_root

    @property
    def allow_code(self) -> bool:
        return self._loader.allow_code

    def _publish(self, name: str, data: dict[str, Any]) -> None:
        if self._event_bus is None:
            return
        try:
            self._event_bus.publish(Event(name=name, data=data))
        except Exception:
            logger.debug("Falha ao publicar evento %s", name, exc_info=True)

    def _record_or_raise(self, plugin_id: str) -> dict[str, Any]:
        if self._repository is not None:
            record = self._repository.get(plugin_id)
            if record is not None:
                return record
        raise PluginNotFoundError(f"Plugin {plugin_id!r} não está instalado")

    def catalog(
        self,
        query: str = "",
        capability: str | None = None,
    ) -> list[dict[str, Any]]:
        installed = {
            record["plugin_id"]: record
            for record in (
                self._repository.list_all() if self._repository is not None else []
            )
        }
        entries: list[dict[str, Any]] = []
        for entry in self._marketplace.search(query, capability):
            item = entry.to_dict()
            record = installed.get(entry.manifest_id)
            item["installed"] = bool(
                record and record.get("version") == entry.version
            )
            item["enabled"] = bool(
                item["installed"] and record.get("enabled")
            )
            item["status"] = record.get("status", "") if record else ""
            item["installed_version"] = (
                record.get("version", "") if record else ""
            )
            entries.append(item)
        return entries

    def list_installed(self) -> list[dict[str, Any]]:
        if self._repository is None:
            return []
        return [
            self._public_installation(record)
            for record in self._repository.list_all()
        ]

    def get_installed(self, plugin_id: str) -> dict[str, Any]:
        return self._public_installation(self._record_or_raise(plugin_id))

    def _public_installation(self, record: dict[str, Any]) -> dict[str, Any]:
        manifest = record.get("manifest") or {}
        active = self._active.get(record["plugin_id"])
        tools = active.context.registered_tools() if active else []
        return {
            "plugin_id": record["plugin_id"],
            "name": manifest.get("name", record["plugin_id"]),
            "version": record["version"],
            "description": manifest.get("description", ""),
            "author": manifest.get("author", ""),
            "tags": list(manifest.get("tags", [])),
            "capabilities": list(manifest.get("capabilities", [])),
            "permissions": list(manifest.get("permissions", [])),
            "status": record.get("status", "installed"),
            "enabled": bool(record.get("enabled")),
            "active": bool(active),
            "digest": record.get("digest", ""),
            "error": record.get("error", ""),
            "installed_by": record.get("installed_by", ""),
            "installed_at": record.get("installed_at", ""),
            "updated_at": record.get("updated_at", ""),
            "tools": tools,
        }

    def _safe_package_dir(self, relative_path: str) -> Path:
        if not relative_path or Path(relative_path).is_absolute():
            raise PluginSecurityError("Caminho de pacote inválido")
        candidate = (self._installed_root / relative_path).resolve()
        try:
            candidate.relative_to(self._installed_root)
        except ValueError as exc:
            raise PluginSecurityError("Caminho de pacote escapa do diretório") from exc
        return candidate

    def _copy_package(self, entry: MarketplaceEntry) -> tuple[Path, str]:
        files = list_package_files(entry.path)
        target_parent = self._installed_root / entry.manifest_id
        target = target_parent / entry.version
        target_parent.mkdir(parents=True, exist_ok=True)
        temp_dir = self._installed_root / f".install-{uuid.uuid4().hex}"
        try:
            temp_dir.mkdir(parents=True, exist_ok=False)
            for source in files:
                relative = source.relative_to(entry.path)
                destination = temp_dir / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
            package = inspect_package(temp_dir)
            if package.digest != entry.digest:
                raise PluginSecurityError(
                    "Digest do pacote mudou entre catálogo e instalação"
                )
            if package.manifest.id != entry.manifest_id or (
                package.manifest.version != entry.version
            ):
                raise PluginSecurityError("Identidade do pacote divergente")
            if target.exists():
                shutil.rmtree(target)
            temp_dir.replace(target)
            return target, package.digest
        except Exception:
            if temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    def install(
        self,
        plugin_id: str,
        username: str,
        *,
        version: str | None = None,
        enable: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            entry = self._marketplace.resolve(plugin_id, version)
            ensure_compatible(inspect_package(entry.path, verify_compatibility=False).manifest)
            if not self._loader.allow_code:
                raise PluginStateError(
                    "Execução de código de plugins desabilitada; "
                    "configure PLUGINS_ALLOW_CODE=true"
                )
            existing = (
                self._repository.get(plugin_id)
                if self._repository is not None
                else None
            )
            if existing is not None:
                if (
                    existing.get("version") == entry.version
                    and existing.get("digest") == entry.digest
                ):
                    if enable and not existing.get("enabled"):
                        return self.enable(plugin_id, username)
                    return self._public_installation(existing)
                raise PluginStateError(
                    f"Plugin {plugin_id!r} já instalado na versão "
                    f"{existing.get('version')}; desinstale antes de trocar"
                )
            target, digest = self._copy_package(entry)
            relative_path = target.relative_to(self._installed_root).as_posix()
            timestamp = _now()
            record: dict[str, Any] = {
                "plugin_id": plugin_id,
                "version": entry.version,
                "manifest_json": entry_manifest_json(entry),
                "digest": digest,
                "package_path": relative_path,
                "enabled": False,
                "status": "installed",
                "error": "",
                "installed_by": username,
                "installed_at": timestamp,
                "updated_at": timestamp,
            }
            if self._repository is not None:
                try:
                    self._repository.create(record)
                except Exception:
                    self._rollback_install(plugin_id, target)
                    raise
            self._publish(
                Events.PLUGIN_INSTALLED,
                {
                    "plugin_id": plugin_id,
                    "version": entry.version,
                    "username": username,
                },
            )
            try:
                if enable:
                    return self.enable(plugin_id, username)
            except Exception:
                self._rollback_install(plugin_id, target)
                self._publish(
                    Events.PLUGIN_FAILED,
                    {"plugin_id": plugin_id, "operation": "install"},
                )
                raise
            if self._repository is not None:
                record = self._repository.get(plugin_id) or record
            return self._public_installation(record)

    def _rollback_install(self, plugin_id: str, target: Path) -> None:
        if self._repository is not None:
            try:
                self._repository.delete(plugin_id)
            except Exception:
                logger.warning(
                    "Falha ao remover registro do plugin %s no rollback",
                    plugin_id,
                    exc_info=True,
                )
        shutil.rmtree(target, ignore_errors=True)
        parent = target.parent
        try:
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass

    def _activate_record(self, record: dict[str, Any]) -> None:
        plugin_id = record["plugin_id"]
        if plugin_id in self._active:
            return
        package_dir = self._safe_package_dir(record.get("package_path", ""))
        package = inspect_package(package_dir, verify_compatibility=False)
        manifest = package.manifest
        if manifest.id != plugin_id or manifest.version != record["version"]:
            raise PluginSecurityError("Manifesto diverge do registro instalado")
        ensure_compatible(manifest)
        if package.digest != record.get("digest"):
            raise PluginSecurityError("Digest do plugin instalado foi alterado")
        stale_package = PluginPackage(
            manifest=manifest, path=package.path, digest=package.digest
        )
        plugin = self._loader.load(stale_package, expected_digest=record["digest"])
        ctx = PluginContext(manifest, self._registry, self._event_bus)
        ctx._open()  # noqa: SLF001 - abertura controlada pelo host
        plugin.attach_context(ctx)
        try:
            plugin.on_activate(ctx)
        except Exception as exc:
            ctx.close()
            plugin.clear_context()
            try:
                plugin.on_deactivate()
            except Exception:
                pass
            raise PluginLoadError(
                f"Falha ao ativar plugin {plugin_id}: {exc}"
            ) from exc
        self._active[plugin_id] = _ActivePlugin(
            plugin_id=plugin_id,
            version=manifest.version,
            plugin=plugin,
            context=ctx,
        )

    def enable(self, plugin_id: str, username: str) -> dict[str, Any]:
        with self._lock:
            record = self._record_or_raise(plugin_id)
            if not self._loader.allow_code:
                raise PluginStateError(
                    "Execução de código de plugins desabilitada; "
                    "configure PLUGINS_ALLOW_CODE=true"
                )
            try:
                self._activate_record(record)
            except Exception as exc:
                if self._repository is not None:
                    self._repository.update_state(
                        plugin_id,
                        enabled=False,
                        status="failed",
                        error=str(exc),
                        updated_at=_now(),
                    )
                self._publish(
                    Events.PLUGIN_FAILED,
                    {"plugin_id": plugin_id, "operation": "enable"},
                )
                raise
            if self._repository is not None:
                record = self._repository.update_state(
                    plugin_id,
                    enabled=True,
                    status="active",
                    error="",
                    updated_at=_now(),
                ) or record
            self._publish(
                Events.PLUGIN_ENABLED,
                {"plugin_id": plugin_id, "username": username},
            )
            return self._public_installation(record)

    def disable(self, plugin_id: str, username: str) -> dict[str, Any]:
        with self._lock:
            record = self._record_or_raise(plugin_id)
            active = self._active.pop(plugin_id, None)
            if active is not None:
                try:
                    active.plugin.on_deactivate()
                except Exception:
                    logger.warning(
                        "on_deactivate falhou para %s", plugin_id, exc_info=True
                    )
                active.context.close()
                active.plugin.clear_context()
            if self._repository is not None:
                record = self._repository.update_state(
                    plugin_id,
                    enabled=False,
                    status="disabled",
                    error="",
                    updated_at=_now(),
                ) or record
            self._publish(
                Events.PLUGIN_DISABLED,
                {"plugin_id": plugin_id, "username": username},
            )
            return self._public_installation(record)

    def uninstall(self, plugin_id: str, username: str) -> None:
        with self._lock:
            record = self._record_or_raise(plugin_id)
            active = self._active.pop(plugin_id, None)
            if active is not None:
                try:
                    active.plugin.on_deactivate()
                except Exception:
                    logger.warning(
                        "on_deactivate falhou para %s", plugin_id, exc_info=True
                    )
                active.context.close()
                active.plugin.clear_context()
            target = self._safe_package_dir(record.get("package_path", ""))
            if self._repository is not None:
                self._repository.delete(plugin_id)
            if target.exists():
                shutil.rmtree(target)
            parent = target.parent
            try:
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
            self._publish(
                Events.PLUGIN_UNINSTALLED,
                {"plugin_id": plugin_id, "username": username},
            )

    def restore_from_database(self) -> None:
        """Reativa plugins instalados habilitados após reinício."""
        with self._lock:
            if self._repository is None:
                return
            for record in self._repository.list_all():
                if not record.get("enabled"):
                    continue
                if not self._loader.allow_code:
                    self._repository.update_state(
                        record["plugin_id"],
                        enabled=False,
                        status="blocked",
                        error="code_execution_disabled",
                        updated_at=_now(),
                    )
                    continue
                try:
                    self._activate_record(record)
                    self._repository.update_state(
                        record["plugin_id"],
                        enabled=True,
                        status="active",
                        error="",
                        updated_at=_now(),
                    )
                except Exception as exc:
                    logger.warning(
                        "Falha ao restaurar plugin %s: %s",
                        record["plugin_id"],
                        exc,
                    )
                    self._repository.update_state(
                        record["plugin_id"],
                        enabled=False,
                        status="failed",
                        error=str(exc),
                        updated_at=_now(),
                    )
                    self._publish(
                        Events.PLUGIN_FAILED,
                        {
                            "plugin_id": record["plugin_id"],
                            "operation": "restore",
                        },
                    )

    def shutdown(self) -> None:
        with self._lock:
            for plugin_id in list(self._active):
                active = self._active.pop(plugin_id)
                try:
                    active.plugin.on_deactivate()
                except Exception:
                    logger.warning(
                        "on_deactivate falhou para %s", plugin_id, exc_info=True
                    )
                active.context.close()
                active.plugin.clear_context()

    def active_tools(self) -> list[str]:
        with self._lock:
            tools: list[str] = []
            for active in self._active.values():
                tools.extend(active.context.registered_tools())
            return sorted(tools)


def entry_manifest_json(entry: MarketplaceEntry) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "id": entry.manifest_id,
            "name": entry.name,
            "version": entry.version,
            "description": entry.description,
            "author": entry.author,
            "license": entry.license,
            "homepage": entry.homepage,
            "tags": list(entry.tags),
            "capabilities": list(entry.capabilities),
            "permissions": list(entry.permissions),
            "entrypoint": entry.entrypoint,
            "min_platform_version": entry.min_platform_version,
            "max_platform_version": entry.max_platform_version,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
