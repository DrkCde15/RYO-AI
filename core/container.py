"""Simple service container with dependency injection.

Modules register services (or have them injected) and resolve
dependencies through the container rather than direct imports.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Optional, TypeVar

from core.exceptions import ServiceNotFoundError
from core.module import Module

if TYPE_CHECKING:
    from core.config import Settings
    from core.events import EventBus

T = TypeVar("T")

logger = logging.getLogger(__name__)


class Container:
    """Service container with lazy initialization.

    Holds:
      - Configuration (Settings)
      - Event bus
      - Registered modules
      - Registered services (any callable/instance)
    """

    def __init__(self, settings: "Settings", event_bus: "EventBus") -> None:
        self._settings = settings
        self._event_bus = event_bus
        self._services: dict[str, Any] = {}
        self._modules: dict[str, Module] = {}
        self._factories: dict[str, callable] = {}

        self._register_core_services()

    def _register_core_services(self) -> None:
        self._services["settings"] = self._settings
        self._services["event_bus"] = self._event_bus

    @property
    def settings(self) -> "Settings":
        return self._settings

    @property
    def event_bus(self) -> "EventBus":
        return self._event_bus

    def register(self, name: str, instance: Any) -> None:
        """Register a concrete instance as a service.

        Args:
            name: Service identifier (e.g., "ai_gateway", "mcp_manager").
            instance: The service instance.
        """
        self._services[name] = instance

    def register_factory(self, name: str, factory: callable) -> None:
        """Register a factory callable for lazy service creation.

        The factory receives the container as its only argument.

        Args:
            name: Service identifier.
            factory: Callable that returns a service instance.
        """
        self._factories[name] = factory

    def resolve(self, name: str) -> Any:
        """Resolve a service by name.

        Tries registered instances first, then factories.

        Args:
            name: Service identifier.

        Returns:
            The service instance.

        Raises:
            ServiceNotFoundError: If no service or factory is registered.
        """
        if name in self._services:
            return self._services[name]
        if name in self._factories:
            instance = self._factories[name](self)
            self._services[name] = instance
            return instance
        raise ServiceNotFoundError(f"Service '{name}' not found in container")

    def has(self, name: str) -> bool:
        """Check if a service is registered."""
        return name in self._services or name in self._factories

    def register_module(self, module: Module, autostart: bool = False) -> None:
        """Register a platform module.

        Args:
            module: A Module instance.
            autostart: If True, immediately calls init() (+ start() if successful).
        """
        self._modules[module.name] = module
        self._services[module.name.lower()] = module
        if autostart:
            module.init()
            module.start()

    def get_module(self, name: str) -> Optional[Module]:
        """Get a registered module by name."""
        return self._modules.get(name)

    def init_modules(self) -> None:
        """Initialize all registered modules."""
        for name, module in self._modules.items():
            try:
                module.init()
                logger.info("Module initialized: %s", name)
            except Exception as exc:
                logger.error("Failed to initialize module %s: %s", name, exc)
                raise

    def start_modules(self) -> None:
        """Start all registered modules."""
        for name, module in self._modules.items():
            try:
                module.start()
                logger.info("Module started: %s", name)
            except Exception as exc:
                logger.error("Failed to start module %s: %s", name, exc)

    def stop_modules(self) -> None:
        """Stop all registered modules (reverse order)."""
        for name in reversed(list(self._modules.keys())):
            try:
                self._modules[name].stop()
                logger.info("Module stopped: %s", name)
            except Exception as exc:
                logger.error("Failed to stop module %s: %s", name, exc)
