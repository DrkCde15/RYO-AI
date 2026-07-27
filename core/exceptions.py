"""Domain exceptions for JARVIS platform.

All exceptions inherit from JARVISError to allow callers to catch
a single base type when needed.
"""


class JARVISError(Exception):
    """Base exception for all JARVIS platform errors."""


class ConfigurationError(JARVISError):
    """Raised when application configuration is invalid or missing."""


class ModuleError(JARVISError):
    """Raised when a module fails to initialize, start, or stop."""


class ServiceNotFoundError(JARVISError, KeyError):
    """Raised when a requested service is not registered in the container."""


class AIProviderError(JARVISError):
    """Raised when an AI provider call fails."""


class AIProviderNotFoundError(AIProviderError):
    """Raised when the requested AI provider is not configured."""


class DatabaseError(JARVISError):
    """Raised on database connection or query failures."""


class AuthenticationError(JARVISError):
    """Raised when user authentication fails."""


class AuthorizationError(JARVISError):
    """Raised when a user lacks permission for an operation."""


class IntegrationError(JARVISError):
    """Raised when an external integration (GitHub, GitLab, etc.) fails."""


class WorkflowError(JARVISError):
    """Raised when a workflow execution fails."""


class TenantError(JARVISError):
    """Raised on multi-tenant isolation violations."""


class EventError(JARVISError):
    """Raised when event bus operations fail."""
