"""Erros do scheduler persistente."""

from __future__ import annotations


class SchedulerServiceError(Exception):
    """Erro base do scheduler persistente."""


class SchedulerValidationError(SchedulerServiceError):
    """Definição de agendamento inválida."""


class SchedulerJobNotFoundError(SchedulerServiceError):
    """Job inexistente."""


class SchedulerJobStateError(SchedulerServiceError):
    """Operação inválida para o estado atual do job."""
