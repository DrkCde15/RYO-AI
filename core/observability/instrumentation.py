"""Atalhos seguros de instrumentação para os módulos do core."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from core.observability.metrics import get_metrics
from core.observability.tracing import Span, SpanKind, get_tracer


@contextmanager
def traced(
    name: str,
    attributes: dict[str, Any] | None = None,
    *,
    kind: SpanKind = SpanKind.INTERNAL,
    traceparent: str | None = None,
) -> Iterator[Span | None]:
    """Abre um span no tracer global; nunca falha o fluxo chamador."""
    try:
        scope = get_tracer().start_as_current_span(
            name,
            kind=kind,
            attributes=attributes,
            traceparent=traceparent,
        )
    except Exception:
        yield None
        return
    with scope as span:
        try:
            yield span
        except Exception as exc:
            try:
                span.set_status("error", str(exc))
            except Exception:
                pass
            raise


def counter(
    name: str, value: float = 1.0, labels: dict[str, Any] | None = None
) -> None:
    try:
        get_metrics().inc(name, value, labels)
    except Exception:
        pass


def gauge(name: str, value: float, labels: dict[str, Any] | None = None) -> None:
    try:
        get_metrics().set_gauge(name, value, labels)
    except Exception:
        pass


def histogram(
    name: str, value: float, labels: dict[str, Any] | None = None
) -> None:
    try:
        get_metrics().observe(name, value, labels)
    except Exception:
        pass
