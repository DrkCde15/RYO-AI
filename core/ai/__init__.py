"""AI Gateway — unified provider abstraction for RYO.

Layers:
  provider.py      — BaseProvider, AIResponse, ProviderConfig, ChatMessage
  openai_compatible.py — OpenAI-compatible provider with retry + rate limiting
  registry.py      — ProviderRegistry (defaults, user creds, env fallback)
  gateway.py       — AIGatewayModule lifecycle (init, start, event hooks)
"""

from core.ai.gateway import AIGatewayModule
from core.ai.provider import AIResponse, BaseProvider, ChatMessage, ProviderConfig
from core.ai.registry import ProviderRegistry

__all__ = [
    "AIGatewayModule",
    "AIResponse",
    "BaseProvider",
    "ChatMessage",
    "ProviderConfig",
    "ProviderRegistry",
]
