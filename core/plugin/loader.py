"""Inspeção e carregamento seguro de pacotes de plugins locais."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.plugin.errors import (
    PluginLoadError,
    PluginManifestError,
    PluginSecurityError,
)
from core.plugin.manifest import (
    PLATFORM_VERSION,
    PluginManifest,
    compute_package_digest,
    ensure_compatible,
    load_manifest_file,
)
from core.plugin.sdk import RYOPlugin


@dataclass(frozen=True)
class PluginPackage:
    manifest: PluginManifest
    path: Path
    digest: str

    @property
    def requires_code(self) -> bool:
        return bool(self.manifest.entrypoint)


def inspect_package(
    package_dir: Path, *, verify_compatibility: bool = True
) -> PluginPackage:
    root = Path(package_dir)
    if root.is_symlink() or not root.is_dir():
        raise PluginSecurityError(f"Diretório de plugin inválido: {root}")
    manifest = load_manifest_file(root / "plugin.json")
    if verify_compatibility:
        ensure_compatible(manifest, PLATFORM_VERSION)
    digest = compute_package_digest(root)
    module_name, class_name = manifest.entrypoint.split(":", 1)
    source = (root / f"{module_name}.py").resolve()
    root_resolved = root.resolve()
    try:
        source.relative_to(root_resolved)
    except ValueError as exc:
        raise PluginSecurityError("Entrypoint escapa do pacote") from exc
    if source.is_symlink() or not source.is_file():
        raise PluginLoadError(
            f"Módulo do plugin não encontrado: {module_name}.py"
        )
    return PluginPackage(manifest=manifest, path=root_resolved, digest=digest)


class PluginLoader:
    """Carrega plugins Python apenas com autorização explícita."""

    def __init__(self, *, allow_code: bool = False) -> None:
        self._allow_code = bool(allow_code)

    @property
    def allow_code(self) -> bool:
        return self._allow_code

    def load(
        self, package: PluginPackage, *, expected_digest: str | None = None
    ) -> RYOPlugin:
        if not self._allow_code:
            raise PluginLoadError(
                "Execução de código de plugins desabilitada; "
                "configure PLUGINS_ALLOW_CODE=true para habilitar"
            )
        actual = compute_package_digest(package.path)
        if actual != package.digest:
            raise PluginSecurityError("Pacote alterado durante a inspeção")
        if expected_digest and actual != expected_digest:
            raise PluginSecurityError(
                "Digest do plugin não corresponde ao registro instalado"
            )
        module_name, class_name = package.manifest.entrypoint.split(":", 1)
        source = package.path / f"{module_name}.py"
        unique_name = f"ryo_plugin_{package.manifest.id.replace('.', '_').replace('-', '_')}_{uuid.uuid4().hex}"
        spec = importlib.util.spec_from_file_location(unique_name, source)
        if spec is None or spec.loader is None:
            raise PluginLoadError(f"Não foi possível carregar {source.name}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[unique_name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            sys.modules.pop(unique_name, None)
            raise PluginLoadError(
                f"Erro ao importar plugin {package.manifest.id}: {exc}"
            ) from exc
        plugin_cls: Any = getattr(module, class_name, None)
        if not isinstance(plugin_cls, type) or not issubclass(
            plugin_cls, RYOPlugin
        ):
            sys.modules.pop(unique_name, None)
            raise PluginLoadError(
                f"{class_name} deve herdar de core.plugin.sdk.RYOPlugin"
            )
        try:
            instance = plugin_cls()
        except Exception as exc:
            sys.modules.pop(unique_name, None)
            raise PluginLoadError(
                f"Falha ao instanciar plugin {package.manifest.id}: {exc}"
            ) from exc
        if not isinstance(instance, RYOPlugin):
            raise PluginLoadError("Instância de plugin inválida")
        return instance
