"""AI Gateway — unified provider abstraction for RYO.

Layers:
  provider.py          — BaseProvider, AIResponse, ProviderConfig, ChatMessage
  resilience.py        — circuit breaker, retry/backoff+jitter, limiter, cache, metrics
  openai_compatible.py — OpenAI-compatible provider with resilient transport
  registry.py          — ProviderRegistry (defaults, user creds, fallbacks, capabilities)
  router.py            — ModelRouter (task routing, fallback, health, observability)
  gateway.py           — AIGatewayModule lifecycle (init, start, event hooks)
"""

from core.ai.gateway import AIGatewayModule
from core.ai.provider import (
    AIResponse,
    BaseProvider,
    ChatMessage,
    ProviderConfig,
    provider_supports_task,
)
from core.ai.registry import ProviderRegistry
from core.ai.resilience import (
    CircuitBreaker,
    CircuitState,
    ConcurrencyLimiter,
    ProviderMetrics,
    ResponseCache,
    RetryPolicy,
    compute_backoff,
    estimate_cost,
    extract_usage,
)
from core.ai.router import ModelRouter

__all__ = [
    "AIGatewayModule",
    "AIResponse",
    "BaseProvider",
    "ChatMessage",
    "CircuitBreaker",
    "CircuitState",
    "ConcurrencyLimiter",
    "ModelRouter",
    "ProviderConfig",
    "ProviderMetrics",
    "ProviderRegistry",
    "ResponseCache",
    "RetryPolicy",
    "compute_backoff",
    "estimate_cost",
    "extract_usage",
    "provider_supports_task",
]
