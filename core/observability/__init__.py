"""Observabilidade nativa do RYO: tracing, métricas e exportadores.

A implementação é autocontida (sem exigir o SDK do OpenTelemetry) e segue o
contrato W3C Trace Context para propagação e o formato OTLP/HTTP JSON para
exportação opcional. Quando ``opentelemetry`` estiver instalado, os dados
continuam compatíveis com o ecossistema OpenTelemetry.
"""

from __future__ import annotations

from core.observability.metrics import MetricsRegistry, get_metrics, set_default_metrics
from core.observability.tracing import (
    SPAN_STATUS_ERROR,
    SPAN_STATUS_OK,
    SPAN_STATUS_UNSET,
    MemorySpanExporter,
    Span,
    SpanKind,
    Tracer,
    get_current_span,
    get_current_trace_id,
    get_tracer,
    parse_traceparent,
    set_default_tracer,
    tracer_scope,
)

__all__ = [
    "MetricsRegistry",
    "MemorySpanExporter",
    "Span",
    "SpanKind",
    "Tracer",
    "SPAN_STATUS_ERROR",
    "SPAN_STATUS_OK",
    "SPAN_STATUS_UNSET",
    "get_current_span",
    "get_current_trace_id",
    "get_metrics",
    "get_tracer",
    "parse_traceparent",
    "set_default_metrics",
    "set_default_tracer",
    "tracer_scope",
]
