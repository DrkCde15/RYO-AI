"""Middleware ASGI de tracing/métricas para requisições HTTP."""

from __future__ import annotations

import time
from typing import Any

from core.observability.metrics import get_metrics
from core.observability.tracing import (
    SPAN_STATUS_ERROR,
    SPAN_STATUS_OK,
    SpanKind,
    get_tracer,
    parse_traceparent,
)


class ObservabilityMiddleware:
    """Cria um span SERVER por requisição e propaga ``traceparent``.

    Implementado em ASGI puro para não interferir em respostas SSE/streaming.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        tracer = get_tracer()
        if not tracer.enabled:
            await self.app(scope, receive, send)
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in (scope.get("headers") or [])
        }
        traceparent = headers.get("traceparent")
        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", ""))
        status_code = 0
        started = time.monotonic()

        attributes = {
            "http.method": method,
            "http.route": path,
            "http.scheme": scope.get("scheme", "http"),
            "http.target": path,
        }
        span_scope = tracer.start_as_current_span(
            f"{method} {path}",
            kind=SpanKind.SERVER,
            attributes=attributes,
            traceparent=traceparent,
        )
        with span_scope as span:
            trace_id = span.trace_id
            span_id = span.span_id

            async def send_wrapper(message: dict[str, Any]) -> None:
                nonlocal status_code
                if message.get("type") == "http.response.start":
                    status_code = int(message.get("status", 200))
                    headers_list = list(message.get("headers") or [])
                    headers_list.append((b"x-trace-id", trace_id.encode("ascii")))
                    headers_list.append(
                        (
                            b"traceparent",
                            f"00-{trace_id}-{span_id}-01".encode("ascii"),
                        )
                    )
                    message = {**message, "headers": headers_list}
                await send(message)

            try:
                await self.app(scope, receive, send_wrapper)
            except Exception as exc:
                span.set_attribute("http.status_code", 500)
                span.set_status(SPAN_STATUS_ERROR, str(exc))
                get_metrics().inc(
                    "http_server_requests_total",
                    1.0,
                    {"method": method, "status": "500"},
                )
                raise
            span.set_attribute("http.status_code", status_code)
            if status_code >= 500:
                span.set_status(SPAN_STATUS_ERROR, f"HTTP {status_code}")
            else:
                span.set_status(SPAN_STATUS_OK)
            get_metrics().inc(
                "http_server_requests_total",
                1.0,
                {"method": method, "status": str(status_code)},
            )
            elapsed_seconds = time.monotonic() - started
            get_metrics().observe(
                "http_server_request_duration_seconds",
                elapsed_seconds,
                {"method": method, "status": str(status_code)},
            )
