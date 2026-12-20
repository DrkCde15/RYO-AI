"""Plugin SDK do RYO.

Plugins são classes Python que herdam ``RYOPlugin`` e recebem um
``PluginContext`` restrito ao manifesto:

- ``register_tool``/``register_action`` exigem a capacidade ``tools:register``
  e só aceitam ferramentas cujas permissões RBAC estejam declaradas no
  manifesto;
- ``subscribe`` exige ``events:subscribe``;
- ao desativar/desinstalar, o contexto remove ferramentas e handlers
  registrados, sem tocar em ferramentas de outros plugins ou do core.
"""

from __future__ import annotations

import logging
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import replace
from typing import Any, Callable

from core.agent.registry import ToolRegistry
from core.agent.tool import (
    BaseTool,
    RiskLevel,
    ToolContext,
    ToolResult,
    ToolSpec,
)
from core.events import EventBus
from core.plugin.errors import (
    PluginCapabilityError,
    PluginManifestError,
    PluginStateError,
)
from core.plugin.manifest import PluginManifest

logger = logging.getLogger(__name__)

TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
EVENT_NAME_RE = re.compile(r"^[a-z][a-z0-9_.]{2,63}$")
MAX_TOOL_TIMEOUT_SECONDS = 300.0


class _NamespacedTool(BaseTool):
    """Envolve uma ferramenta de plugin com nome/permissões do manifesto."""

    def __init__(
        self, plugin_id: str, tool: BaseTool, permissions: tuple[str, ...]
    ) -> None:
        original = tool.spec
        self._tool = tool
        self.spec = replace(
            original,
            name=f"plugin.{plugin_id}.{original.name}",
            permissions=tuple(permissions),
        )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        return self._tool.execute(args, ctx)


class _ActionTool(BaseTool):
    """Adapta uma função Python simples para ``BaseTool`` do SDK."""

    def __init__(
        self,
        *,
        name: str,
        description: str,
        handler: Callable[[dict[str, Any], ToolContext], Any],
        spec: ToolSpec,
    ) -> None:
        self.spec = spec
        self._handler = handler

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        result = self._handler(dict(args or {}), ctx)
        if isinstance(result, ToolResult):
            return result
        return ToolResult(observation=str(result), status="success")


class PluginContext:
    """Contexto restrito entregue ao plugin durante ``on_activate``."""

    def __init__(
        self,
        manifest: PluginManifest,
        registry: ToolRegistry,
        event_bus: EventBus | None = None,
    ) -> None:
        self.manifest = manifest
        self._registry = registry
        self._event_bus = event_bus
        self._tools: list[str] = []
        self._subscriptions: list[tuple[str, Callable[[Any], None]]] = []
        self._active = False
        self._lock = threading.RLock()

    @property
    def plugin_id(self) -> str:
        return self.manifest.id

    @property
    def active(self) -> bool:
        return self._active

    def _open(self) -> None:
        with self._lock:
            self._active = True

    def close(self) -> None:
        with self._lock:
            self._active = False
            for event_name, handler in reversed(self._subscriptions):
                if self._event_bus is not None:
                    self._event_bus.unsubscribe(event_name, handler)
            self._subscriptions.clear()
            for tool_name in reversed(self._tools):
                if self._registry.has(tool_name):
                    self._registry.unregister(tool_name)
            self._tools.clear()

    def require_capability(self, capability: str) -> None:
        if capability not in self.manifest.capabilities:
            raise PluginCapabilityError(
                f"Plugin {self.plugin_id} não declarou a capacidade {capability!r}"
            )

    def register_tool(self, tool: BaseTool) -> str:
        with self._lock:
            if not self._active:
                raise PluginStateError("PluginContext não está ativo")
            self.require_capability("tools:register")
            if not isinstance(tool, BaseTool):
                raise PluginManifestError("register_tool exige uma BaseTool")
            original = tool.spec
            if not TOOL_NAME_RE.match(original.name):
                raise PluginManifestError(
                    f"Nome de ferramenta inválido: {original.name!r}"
                )
            declared = set(self.manifest.permissions)
            undeclared = sorted(set(original.permissions) - declared)
            if undeclared:
                raise PluginCapabilityError(
                    f"Ferramenta {original.name!r} exige permissões não declaradas: "
                    + ", ".join(undeclared)
                )
            if not original.timeout_seconds or original.timeout_seconds <= 0:
                raise PluginManifestError("timeout_seconds deve ser positivo")
            if original.timeout_seconds > MAX_TOOL_TIMEOUT_SECONDS:
                raise PluginManifestError(
                    f"timeout_seconds excede {MAX_TOOL_TIMEOUT_SECONDS:.0f}s"
                )
            namespaced = f"plugin.{self.plugin_id}.{original.name}"
            if self._registry.has(namespaced):
                raise PluginStateError(f"Ferramenta já registrada: {namespaced}")
            wrapped = _NamespacedTool(
                self.plugin_id, tool, tuple(self.manifest.permissions)
            )
            self._registry.register(wrapped)
            self._tools.append(namespaced)
            return namespaced

    def register_action(
        self,
        name: str,
        description: str,
        handler: Callable[[dict[str, Any], ToolContext], Any],
        *,
        parameters: dict[str, str] | None = None,
        required_parameters: tuple[str, ...] = (),
        input_schema: dict[str, Any] | None = None,
        risk: RiskLevel = RiskLevel.SAFE,
        requires_confirmation: bool = False,
        idempotent: bool = True,
        timeout_seconds: float = 30.0,
    ) -> str:
        """Atalho do SDK para registrar uma ação Python como ferramenta."""
        if not TOOL_NAME_RE.match(name):
            raise PluginManifestError(f"Nome de ferramenta inválido: {name!r}")
        if not description.strip():
            raise PluginManifestError("Descrição da ação é obrigatória")
        if input_schema is None:
            schema_props = {
                key: {"type": "string", "description": desc}
                for key, desc in (parameters or {}).items()
            }
            input_schema = {
                "type": "object",
                "properties": schema_props,
                "additionalProperties": True,
            }
            existing_required = tuple(required_parameters)
            if existing_required:
                input_schema["required"] = list(existing_required)
        if not isinstance(input_schema, dict):
            raise PluginManifestError("input_schema deve ser um objeto JSON")
        properties = input_schema.get("properties") or {}
        legacy_params = {
            str(key): str((value or {}).get("description", ""))
            for key, value in properties.items()
            if isinstance(value, dict)
        }
        required = tuple(str(item) for item in (input_schema.get("required") or []))
        spec = ToolSpec(
            name=name,
            description=description.strip(),
            parameters=legacy_params,
            requires_confirmation=requires_confirmation,
            risk=risk,
            input_schema=input_schema,
            required_parameters=required,
            permissions=tuple(self.manifest.permissions),
            timeout_seconds=float(timeout_seconds),
            idempotent=idempotent,
        )
        tool = _ActionTool(
            name=name,
            description=description,
            handler=handler,
            spec=spec,
        )
        return self.register_tool(tool)

    def subscribe(
        self, event_name: str, handler: Callable[[Any], None]
    ) -> None:
        with self._lock:
            if not self._active:
                raise PluginStateError("PluginContext não está ativo")
            self.require_capability("events:subscribe")
            if not EVENT_NAME_RE.match(str(event_name or "")):
                raise PluginManifestError(f"Evento inválido: {event_name!r}")
            if not callable(handler):
                raise PluginManifestError("Handler de evento deve ser chamável")
            if self._event_bus is None:
                raise PluginStateError("Event bus indisponível")
            self._event_bus.subscribe(event_name, handler)
            self._subscriptions.append((event_name, handler))

    def registered_tools(self) -> list[str]:
        with self._lock:
            return list(self._tools)


class RYOPlugin(ABC):
    """Classe base de plugins executáveis do RYO."""

    def __init__(self) -> None:
        self._context: PluginContext | None = None

    @property
    def context(self) -> PluginContext | None:
        return self._context

    def attach_context(self, context: PluginContext) -> None:
        self._context = context

    def clear_context(self) -> None:
        self._context = None

    @abstractmethod
    def on_activate(self, context: PluginContext) -> None:
        """Registra ferramentas/handlers usando apenas o contexto recebido."""

    def on_deactivate(self) -> None:
        """Libera recursos próprios; o contexto já remove registros."""


Plugin = RYOPlugin
