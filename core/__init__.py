"""RYO Core — Application Kernel.

The core is the foundation of the RYO platform. It provides:

- Configuration management       (core.config)
- Dependency injection           (core.container)
- Event bus (pub/sub)            (core.events)
- Module lifecycle management    (core.module)
- Structured exceptions          (core.exceptions)

No module should depend directly on another.
All cross-module communication goes through the core.
"""

from core.config import Settings, get_settings, load_settings
from core.container import Container
from core.events import Event, EventBus, Events
from core.exceptions import (
    AIProviderError,
    AIProviderNotFoundError,
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    DatabaseError,
    EventError,
    IntegrationError,
    RYOError,
    ModuleError,
    ServiceNotFoundError,
    TenantError,
    WorkflowError,
)
from core.module import Module

__all__ = [
    "Settings",
    "get_settings",
    "load_settings",
    "Container",
    "Event",
    "EventBus",
    "Events",
    "Module",
    "init_core",
    "RYOError",
    "ConfigurationError",
    "ModuleError",
    "ServiceNotFoundError",
    "AIProviderError",
    "AIProviderNotFoundError",
    "DatabaseError",
    "AuthenticationError",
    "AuthorizationError",
    "IntegrationError",
    "WorkflowError",
    "TenantError",
    "EventError",
]

_core_container: Container | None = None


def init_core(reload_config: bool = False) -> Container:
    """Initialize the RYO Core infrastructure.

    Call once at application startup. Sets up configuration,
    event bus, and service container. Returns the Container
    for registering modules and resolving services.

    Args:
        reload_config: Force reload configuration from .env.

    Returns:
        The application service container.

    Example:
        >>> from core import init_core
        >>> container = init_core()
        >>> settings = container.settings
        >>> event_bus = container.event_bus
    """
    global _core_container

    if _core_container is not None and not reload_config:
        return _core_container

    settings = load_settings(reload=reload_config)
    event_bus = EventBus()
    container = Container(settings, event_bus)

    from core.database.module import DatabaseModule
    container.register_module(DatabaseModule(container), autostart=True)

    from core.ai.gateway import AIGatewayModule
    container.register_module(AIGatewayModule(container), autostart=True)

    from core.agent.orchestrator import AgentOrchestratorModule
    container.register_module(AgentOrchestratorModule(container), autostart=True)

    from core.observability.module import ObservabilityModule
    container.register_module(ObservabilityModule(container), autostart=True)

    from core.knowledge.module import KnowledgeModule
    container.register_module(KnowledgeModule(container), autostart=True)

    from core.memory.module import MemoryModule
    container.register_module(MemoryModule(container), autostart=True)

    from core.workflow.module import WorkflowModule
    container.register_module(WorkflowModule(container), autostart=True)

    from core.plugin.module import PluginModule
    container.register_module(PluginModule(container), autostart=True)

    from core.scheduler.module import SchedulerModule
    container.register_module(SchedulerModule(container), autostart=True)

    from core.identity.module import IdentityModule
    container.register_module(IdentityModule(container), autostart=True)

    from core.integrations.module import IntegrationModule
    container.register_module(IntegrationModule(container), autostart=True)

    _core_container = container
    return container


def get_container() -> Container:
    """Return the initialized core container.

    Raises RuntimeError if init_core() has not been called.
    """
    if _core_container is None:
        raise RuntimeError(
            "Core not initialized. Call core.init_core() at application startup."
        )
    return _core_container
