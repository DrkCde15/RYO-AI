"""Base module class for RYO platform.

All platform modules follow this lifecycle:
  1. __init__   — receive dependencies (no side effects)
  2. init()     — register event handlers, create resources
  3. start()    — begin background work (threads, connections)
  4. stop()     — tear down resources gracefully
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from core.container import Container

logger = logging.getLogger(__name__)


class Module(ABC):
    """Abstract base class for all RYO modules.

    Each module represents a bounded capability (e.g., AI gateway,
    identity, knowledge, MCP manager) with a managed lifecycle.
    Modules communicate via the event bus, never via direct imports.
    """

    def __init__(self, container: "Container") -> None:
        self.container = container
        self._initialized = False
        self._started = False
        self._logger = logging.getLogger(self.__class__.__module__)

    @property
    def name(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    def init(self) -> None:
        """Initialize the module.

        Called once after all modules are instantiated.
        Register event handlers, validate configuration, create resources.

        Raises:
            core.exceptions.ModuleError: on initialization failure.
        """

    def start(self) -> None:
        """Start background work.

        Called after all modules have been initialized.
        Start threads, open connections, begin listening.
        """
        self._started = True

    def stop(self) -> None:
        """Stop the module and release resources.

        Called on application shutdown.
        """
        self._started = False
        self._initialized = False
