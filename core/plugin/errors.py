"""Erros do Plugin SDK e do Marketplace."""

from __future__ import annotations


class PluginError(Exception):
    """Erro base de plugins."""


class PluginManifestError(PluginError):
    """Manifesto inválido ou ausente."""


class PluginCompatibilityError(PluginError):
    """Plugin incompatível com a versão da plataforma."""


class PluginNotFoundError(PluginError):
    """Plugin não encontrado no catálogo ou instalações."""


class PluginCapabilityError(PluginError):
    """Plugin tentou usar capacidade/permissão não declarada."""


class PluginLoadError(PluginError):
    """Falha ao carregar ou instanciar o código do plugin."""


class PluginStateError(PluginError):
    """Operação inválida para o estado atual do plugin."""


class PluginSecurityError(PluginError):
    """Pacote de plugin violou uma regra de segurança."""
