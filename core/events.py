"""Simple in-process event bus for RYO platform.

Provides pub/sub communication between modules without direct coupling.
Future: can be backed by Redis/RabbitMQ for跨-process events.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from core.exceptions import EventError

logger = logging.getLogger(__name__)

EventHandler = Callable[["Event"], None]


@dataclass
class Event:
    """Immutable event payload."""
    name: str
    data: dict[str, Any] = field(default_factory=dict)
    source: str = ""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    tenant_id: Optional[str] = None


class EventBus:
    """Publish-subscribe event bus.

    Modules register handlers for event names they care about.
    When an event is published, all registered handlers are called.
    """

    def __init__(self) -> None:
        self._subscribers: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        """Register a handler for a specific event name.

        Args:
            event_name: Name of the event to listen for.
            handler: Callable that receives the Event.
        """
        if event_name not in self._subscribers:
            self._subscribers[event_name] = []
        self._subscribers[event_name].append(handler)

    def unsubscribe(self, event_name: str, handler: EventHandler) -> None:
        """Remove a previously registered handler.

        Args:
            event_name: Name of the event.
            handler: The handler to remove.
        """
        handlers = self._subscribers.get(event_name, [])
        if handler in handlers:
            handlers.remove(handler)

    def publish(self, event: Event) -> None:
        """Publish an event to all registered handlers.

        Args:
            event: The event to publish.

        Raises:
            EventError: If a handler raises an exception.
        """
        handlers = self._subscribers.get(event.name, [])
        for handler in handlers:
            try:
                handler(event)
            except Exception as exc:
                logger.error(
                    "Event handler %s failed for event %s: %s",
                    handler.__name__,
                    event.name,
                    exc,
                )

    def clear(self) -> None:
        """Remove all subscribers."""
        self._subscribers.clear()


# Pre-defined event names for cross-module communication
class Events:
    APP_STARTUP = "app.startup"
    APP_SHUTDOWN = "app.shutdown"
    USER_LOGIN = "user.login"
    USER_LOGOUT = "user.logout"
    TOOL_EXECUTED = "tool.executed"
    AGENT_RAN = "agent.ran"
    SUPERVISOR_RAN = "supervisor.ran"
    AI_REQUEST = "ai.request"
    AI_RESPONSE = "ai.response"
    DOCUMENT_GENERATED = "document.generated"
    WORKFLOW_STARTED = "workflow.started"
    WORKFLOW_COMPLETED = "workflow.completed"
    WORKFLOW_FAILED = "workflow.failed"
    MCP_TOOL_CALLED = "mcp.tool.called"
    ERROR_OCCURRED = "error.occurred"
    PLUGIN_INSTALLED = "plugin.installed"
    PLUGIN_ENABLED = "plugin.enabled"
    PLUGIN_DISABLED = "plugin.disabled"
    PLUGIN_UNINSTALLED = "plugin.uninstalled"
    PLUGIN_FAILED = "plugin.failed"
    WORKFLOW_CREATED = "workflow.created"
    WORKFLOW_UPDATED = "workflow.updated"
    WORKFLOW_DELETED = "workflow.deleted"
    WORKFLOW_RUN_STARTED = "workflow.run.started"
    WORKFLOW_RUN_FINISHED = "workflow.run.finished"
    SCHEDULER_JOB_CREATED = "scheduler.job.created"
    SCHEDULER_JOB_UPDATED = "scheduler.job.updated"
    SCHEDULER_JOB_DELETED = "scheduler.job.deleted"
    SCHEDULER_JOB_STARTED = "scheduler.job.started"
    SCHEDULER_JOB_FINISHED = "scheduler.job.finished"
