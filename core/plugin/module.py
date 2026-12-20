"""Módulo de plugins: catálogo local, instalação e ciclo de vida.

Serviços registrados no container:

- ``plugin_marketplace``: catálogo de pacotes locais confiáveis;
- ``plugin_manager``: gerencia instalação, ativação e ferramentas de plugins;
- ``plugin_module``: este módulo.

A execução de código de plugin é opt-in (``PLUGINS_ALLOW_CODE=true``).
Sem essa autorização explícita o catálogo continua visível, mas instalar
ou ativar plugins falha de forma fechada.
"""

from __future__ import annotations

import logging
from pathlib import Path

from core.module import Module
from core.plugin.manager import PluginManager
from core.plugin.marketplace import Marketplace

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _resolve_dir(configured: str, default: Path) -> Path:
    raw = str(configured or "").strip()
    if not raw:
        return default
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = _PROJECT_ROOT / path
    return path.resolve()


class PluginModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._manager: PluginManager | None = None
        self._marketplace: Marketplace | None = None

    @property
    def manager(self) -> PluginManager:
        assert self._manager is not None
        return self._manager

    @property
    def marketplace(self) -> Marketplace:
        assert self._marketplace is not None
        return self._marketplace

    def init(self) -> None:
        settings = self.container.settings
        builtin_dir = _resolve_dir(
            getattr(settings, "plugins_builtin_dir", ""),
            _PROJECT_ROOT / "plugins" / "builtin",
        )
        installed_dir = _resolve_dir(
            getattr(settings, "plugins_dir", ""),
            _PROJECT_ROOT / "plugins_installed",
        )
        allow_code = bool(getattr(settings, "plugins_allow_code", False))

        self._marketplace = Marketplace(roots=[builtin_dir])

        repository = self._resolve_optional("plugin_repository")
        registry = self._resolve_optional("tool_registry")
        if registry is None:
            logger.warning(
                "tool_registry indisponível no init do PluginModule; "
                "plugins não poderão registrar ferramentas"
            )
            from core.agent.registry import ToolRegistry

            registry = ToolRegistry()

        self._manager = PluginManager(
            repository=repository,
            marketplace=self._marketplace,
            tool_registry=registry,
            event_bus=self.container.event_bus,
            installed_root=installed_dir,
            allow_code=allow_code,
        )

        self.container.register("plugin_marketplace", self._marketplace)
        self.container.register("plugin_manager", self._manager)
        self.container.register("plugin_module", self)
        logger.info(
            "Plugin module initialized (catalog=%s, installed_root=%s, allow_code=%s)",
            builtin_dir,
            installed_dir,
            allow_code,
        )

    def start(self) -> None:
        self.manager.restore_from_database()

    def stop(self) -> None:
        if self._manager is not None:
            self._manager.shutdown()

    def _resolve_optional(self, name: str):
        try:
            return self.container.resolve(name)
        except Exception:
            return None
