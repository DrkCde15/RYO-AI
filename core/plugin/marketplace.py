"""Catálogo local do Marketplace de plugins.

O Marketplace lê pacotes de diretórios de catálogo confiáveis (builtin e
opcionalmente catálogos locais adicionais), valida cada manifesto, calcula
o digest do pacote e expõe busca/filtro/inspeção. A instalação é feita pelo
``PluginManager``, que copia o pacote, confere o digest e persiste o estado.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.plugin.errors import PluginError, PluginNotFoundError
from core.plugin.loader import PluginPackage, inspect_package
from core.plugin.manifest import (
    SUPPORTED_CAPABILITIES,
    compare_semver,
    is_compatible,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MarketplaceEntry:
    manifest_id: str
    name: str
    version: str
    description: str
    author: str
    license: str
    homepage: str
    tags: tuple[str, ...]
    capabilities: tuple[str, ...]
    permissions: tuple[str, ...]
    entrypoint: str
    min_platform_version: str
    max_platform_version: str | None
    digest: str
    source: str
    path: Path
    compatible: bool

    @classmethod
    def from_package(cls, package: PluginPackage, source: str) -> "MarketplaceEntry":
        manifest = package.manifest
        return cls(
            manifest_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            description=manifest.description,
            author=manifest.author,
            license=manifest.license,
            homepage=manifest.homepage,
            tags=tuple(manifest.tags),
            capabilities=tuple(manifest.capabilities),
            permissions=tuple(manifest.permissions),
            entrypoint=manifest.entrypoint,
            min_platform_version=manifest.min_platform_version,
            max_platform_version=manifest.max_platform_version,
            digest=package.digest,
            source=source,
            path=package.path,
            compatible=is_compatible(manifest),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.manifest_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "license": self.license,
            "homepage": self.homepage,
            "tags": list(self.tags),
            "capabilities": list(self.capabilities),
            "permissions": list(self.permissions),
            "entrypoint": self.entrypoint,
            "min_platform_version": self.min_platform_version,
            "max_platform_version": self.max_platform_version,
            "digest": self.digest,
            "source": self.source,
            "compatible": self.compatible,
        }


class Marketplace:
    """Catálogo de plugins baseado em diretórios locais versionados."""

    def __init__(self, roots: list[Path] | None = None) -> None:
        self._roots = [Path(root) for root in (roots or [])]

    @property
    def roots(self) -> list[Path]:
        return list(self._roots)

    def list_entries(self) -> list[MarketplaceEntry]:
        entries: list[MarketplaceEntry] = []
        seen: set[tuple[str, str]] = set()
        for root in self._roots:
            if not root.is_dir():
                continue
            for child in sorted(root.iterdir(), key=lambda p: p.name):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                manifest_path = child / "plugin.json"
                if not manifest_path.is_file():
                    continue
                try:
                    package = inspect_package(child, verify_compatibility=False)
                    key = (package.manifest.id, package.manifest.version)
                    if key in seen:
                        logger.warning(
                            "Plugin duplicado no catálogo ignorado: %s@%s",
                            key[0],
                            key[1],
                        )
                        continue
                    seen.add(key)
                    entries.append(MarketplaceEntry.from_package(package, source="builtin"))
                except PluginError as exc:
                    logger.warning(
                        "Pacote inválido no catálogo %s: %s", child, exc
                    )
                    continue
        entries.sort(key=lambda e: (e.manifest_id, _version_sort_key(e.version)))
        return entries

    def search(
        self, query: str = "", capability: str | None = None
    ) -> list[MarketplaceEntry]:
        if capability is not None and capability not in SUPPORTED_CAPABILITIES:
            raise PluginError(f"Capacidade desconhecida: {capability!r}")
        needle = (query or "").strip().lower()
        results: list[MarketplaceEntry] = []
        for entry in self.list_entries():
            if capability and capability not in entry.capabilities:
                continue
            if needle:
                haystack = " ".join(
                    [
                        entry.manifest_id,
                        entry.name,
                        entry.description,
                        " ".join(entry.tags),
                    ]
                ).lower()
                if needle not in haystack:
                    continue
            results.append(entry)
        return results

    def resolve(self, plugin_id: str, version: str | None = None) -> MarketplaceEntry:
        candidates = [
            entry
            for entry in self.list_entries()
            if entry.manifest_id == plugin_id
            and (version is None or entry.version == version)
        ]
        if not candidates:
            suffix = f" versão {version}" if version else ""
            raise PluginNotFoundError(
                f"Plugin {plugin_id!r}{suffix} não encontrado no catálogo"
            )
        candidates.sort(
            key=lambda entry: _version_sort_key(entry.version), reverse=True
        )
        return candidates[0]


def _version_sort_key(version: str) -> tuple[Any, ...]:
    core = version.split("-", 1)[0]
    parts = []
    for part in core.split("."):
        try:
            parts.append(int(part))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    prerelease = version.split("-", 1)[1] if "-" in version else ""
    # Versão estável > pré-release (mesmo núcleo): flag 1 para estável.
    return tuple(parts[:3]) + (1 if not prerelease else 0, prerelease)
