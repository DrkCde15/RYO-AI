"""Integrations — managed third-party service connections for RYO.

Layers:
  base.py     — BaseIntegration ABC, IntegrationConfig
  registry.py — IntegrationRegistry (service → provider mapping)
  github.py   — GitHubIntegration, GitLabIntegration
  module.py   — IntegrationModule lifecycle
"""

from core.integrations.base import BaseIntegration, IntegrationConfig
from core.integrations.github import GitHubIntegration
from core.integrations.github import GitLabIntegration
from core.integrations.module import IntegrationModule
from core.integrations.registry import IntegrationRegistry

__all__ = [
    "BaseIntegration",
    "GitHubIntegration",
    "GitLabIntegration",
    "IntegrationConfig",
    "IntegrationModule",
    "IntegrationRegistry",
]
