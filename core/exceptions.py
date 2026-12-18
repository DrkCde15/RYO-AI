"""Domain exceptions for RYO platform.

All exceptions inherit from RYOError to allow callers to catch
a single base type when needed.
"""


class RYOError(Exception):
    """Base exception for all RYO platform errors."""


class ConfigurationError(RYOError):
    """Raised when application configuration is invalid or missing."""


class ModuleError(RYOError):
    """Raised when a module fails to initialize, start, or stop."""


class ServiceNotFoundError(RYOError, KeyError):
    """Raised when a requested service is not registered in the container."""


class AIProviderError(RYOError):
    """Raised when an AI provider call fails."""


class AIProviderNotFoundError(AIProviderError):
    """Raised when the requested AI provider is not configured."""


class DatabaseError(RYOError):
    """Raised on database connection or query failures."""


class AuthenticationError(RYOError):
    """Raised when user authentication fails."""


class AuthorizationError(RYOError):
    """Raised when a user lacks permission for an operation."""


class IntegrationError(RYOError):
    """Raised when an external integration (GitHub, GitLab, etc.) fails."""


class WorkflowError(RYOError):
    """Raised when a workflow execution fails."""


class TenantError(RYOError):
    """Raised on multi-tenant isolation violations."""


class EventError(RYOError):
    """Raised when event bus operations fail."""


class EmbeddingError(RYOError):
    """Base error for the embedding layer."""


class EmbeddingUnavailableError(EmbeddingError):
    """Raised when no real embedding backend is available."""


class RerankerUnavailableError(EmbeddingError):
    """Raised when a requested reranker backend is unavailable."""
