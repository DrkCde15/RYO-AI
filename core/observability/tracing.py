"""Tracing compatível com W3C Trace Context e exportação OTLP/HTTP JSON."""

from __future__ import annotations

import contextvars
import json
import logging
import re
import secrets
import threading
import time
import urllib.request
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

SPAN_STATUS_UNSET = "unset"
SPAN_STATUS_OK = "ok"
SPAN_STATUS_ERROR = "error"

_TRACEPARENT_RE = re.compile(
    r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$"
)
_MAX_ATTRIBUTE_STR = 2048
_MAX_ATTRIBUTES = 64


class SpanKind(str, Enum):
    INTERNAL = "internal"
    SERVER = "server"
    CLIENT = "client"
    PRODUCER = "producer"
    CONSUMER = "consumer"


_OTLP_KINDS = {
    SpanKind.INTERNAL: 1,
    SpanKind.SERVER: 2,
    SpanKind.CLIENT: 3,
    SpanKind.PRODUCER: 4,
    SpanKind.CONSUMER: 5,
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat()


def _new_trace_id() -> str:
    return secrets.token_hex(16)


def _new_span_id() -> str:
    return secrets.token_hex(8)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:_MAX_ATTRIBUTE_STR]
    if depth >= 2:
        return str(value)[:_MAX_ATTRIBUTE_STR]
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth=depth + 1) for item in value[:16]]
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in list(value.items())[:16]:
            sanitized[str(key)[:128]] = _sanitize_value(item, depth=depth + 1)
        return sanitized
    return str(value)[:_MAX_ATTRIBUTE_STR]


def sanitize_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in list((attributes or {}).items())[:_MAX_ATTRIBUTES]:
        result[str(key)[:128]] = _sanitize_value(value)
    return result


def parse_traceparent(header: str | None) -> tuple[str, str] | None:
    """Extrai ``(trace_id, parent_span_id)`` de um header W3C válido."""
    if not header:
        return None
    match = _TRACEPARENT_RE.match(str(header).strip().lower())
    if not match:
        return None
    trace_id, span_id, flags = match.groups()
    if trace_id == "0" * 32 or span_id == "0" * 16:
        return None
    if int(flags, 16) & 0x01 == 0:
        # Amostragem não obrigatória; mantemos a correlação mesmo sem flag.
        pass
    return trace_id, span_id


class Span:
    """Registro imutável de um span (os setters são usados via contexto)."""

    def __init__(
        self,
        *,
        name: str,
        trace_id: str,
        span_id: str,
        parent_span_id: str | None,
        service_name: str,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: dict[str, Any] | None = None,
        start_time: datetime | None = None,
    ) -> None:
        self.name = name
        self.trace_id = trace_id
        self.span_id = span_id
        self.parent_span_id = parent_span_id
        self.service_name = service_name
        self.kind = kind
        self.attributes: dict[str, Any] = sanitize_attributes(attributes)
        self.events: list[dict[str, Any]] = []
        self.status = SPAN_STATUS_UNSET
        self.error = ""
        self.start_time = start_time or _utc_now()
        self.end_time: datetime | None = None
        self.duration_ms = 0.0

    def set_attribute(self, key: str, value: Any) -> None:
        if len(self.attributes) >= _MAX_ATTRIBUTES and key not in self.attributes:
            return
        self.attributes[str(key)[:128]] = _sanitize_value(value)

    def add_event(self, name: str, attributes: dict[str, Any] | None = None) -> None:
        self.events.append(
            {
                "name": str(name)[:160],
                "time": _iso(_utc_now()),
                "attributes": sanitize_attributes(attributes),
            }
        )

    def set_status(self, status: str, error: str = "") -> None:
        self.status = status if status in (
            SPAN_STATUS_UNSET,
            SPAN_STATUS_OK,
            SPAN_STATUS_ERROR,
        ) else (SPAN_STATUS_OK if status else SPAN_STATUS_ERROR)
        if error:
            self.error = str(error)[:1000]

    def finish(self, status: str | None = None, error: str = "") -> None:
        if self.end_time is not None:
            return
        if status is not None:
            self.set_status(status, error)
        elif status is None and self.status == SPAN_STATUS_UNSET:
            self.status = SPAN_STATUS_OK if not error else SPAN_STATUS_ERROR
        self.end_time = _utc_now()
        self.duration_ms = max(
            0.0, (self.end_time - self.start_time).total_seconds() * 1000.0
        )

    def traceparent(self) -> str:
        return f"00-{self.trace_id}-{self.span_id}-01"

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind.value,
            "service_name": self.service_name,
            "status": self.status,
            "error": self.error,
            "start_time": _iso(self.start_time),
            "end_time": _iso(self.end_time) if self.end_time else None,
            "duration_ms": round(self.duration_ms, 3),
            "attributes": dict(self.attributes),
            "events": list(self.events),
        }


_current_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar(
    "ryo_current_span", default=None
)
_remote_parent: contextvars.ContextVar[tuple[str, str] | None] = (
    contextvars.ContextVar("ryo_remote_parent", default=None)
)


def get_current_span() -> Span | None:
    return _current_span.get()


def get_current_trace_id() -> str:
    span = _current_span.get()
    if span is not None:
        return span.trace_id
    remote = _remote_parent.get()
    return remote[0] if remote else ""


def current_traceparent() -> str:
    """Retorna o traceparent ativo (span atual ou pai remoto)."""
    span = _current_span.get()
    if span is not None:
        return span.traceparent()
    remote = _remote_parent.get()
    if remote:
        return f"00-{remote[0]}-{remote[1]}-01"
    return ""


@contextmanager
def trace_context_from_header(header: str | None) -> Iterator[None]:
    """Anexa um traceparent remoto como pai para spans criados no bloco."""
    parsed = parse_traceparent(header)
    token = _remote_parent.set(parsed) if parsed else None
    try:
        yield
    finally:
        if token is not None:
            _remote_parent.reset(token)


class MemorySpanExporter:
    """Buffer circular em memória consultado pela API de observabilidade."""

    def __init__(self, max_spans: int = 1000) -> None:
        self._max_spans = max(1, int(max_spans))
        self._spans: deque[dict[str, Any]] = deque(maxlen=self._max_spans)
        self._lock = threading.Lock()

    @property
    def max_spans(self) -> int:
        return self._max_spans

    def export(self, span_data: dict[str, Any]) -> None:
        with self._lock:
            self._spans.append(span_data)

    def count(self) -> int:
        with self._lock:
            return len(self._spans)

    def clear(self) -> None:
        with self._lock:
            self._spans.clear()

    def get_spans(
        self,
        *,
        trace_id: str | None = None,
        name: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(1000, int(limit)))
        with self._lock:
            spans = list(self._spans)
        if trace_id:
            spans = [s for s in spans if s.get("trace_id") == trace_id]
        if name:
            spans = [s for s in spans if s.get("name") == name]
        if status:
            spans = [s for s in spans if s.get("status") == status]
        spans.sort(key=lambda s: s.get("start_time", ""))
        return spans[-limit:]


class JsonlSpanExporter:
    """Exportador append-only em JSON Lines (uma linha por span)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self.exported = 0
        self.failed = 0

    def export(self, span_data: dict[str, Any]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(span_data, ensure_ascii=False, default=str)
            with self._lock:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
                self.exported += 1
        except Exception:
            self.failed += 1
            logger.warning("Falha ao exportar span JSONL", exc_info=True)


def _otlp_any_value(value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple, dict)):
        return {"stringValue": json.dumps(value, ensure_ascii=False, default=str)}
    return {"stringValue": str(value)}


def _to_unix_nano(iso_value: str | None) -> str:
    if not iso_value:
        return "0"
    try:
        parsed = datetime.fromisoformat(iso_value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return str(int(parsed.timestamp() * 1_000_000_000))
    except Exception:
        return "0"


class OtlpHttpExporter:
    """Exporta spans em OTLP/HTTP JSON (``POST <endpoint>/v1/traces``)."""

    def __init__(self, endpoint: str, *, timeout: float = 2.0) -> None:
        endpoint = str(endpoint or "").strip().rstrip("/")
        if endpoint and not endpoint.endswith("/v1/traces"):
            endpoint = f"{endpoint}/v1/traces"
        self.endpoint = endpoint
        self.timeout = timeout
        self._lock = threading.Lock()
        self.exported = 0
        self.failed = 0
        self.last_error = ""

    def build_payload(self, span_data: dict[str, Any]) -> dict[str, Any]:
        kind_value = _OTLP_KINDS.get(SpanKind(span_data.get("kind", "internal")), 1)
        attributes = []
        for key, value in (span_data.get("attributes") or {}).items():
            attributes.append({"key": key, "value": _otlp_any_value(value)})
        status: dict[str, Any] = {
            "code": 2
            if span_data.get("status") == SPAN_STATUS_ERROR
            else 1
        }
        if span_data.get("error"):
            status["message"] = str(span_data["error"])[:1000]
        span = {
            "traceId": span_data["trace_id"],
            "spanId": span_data["span_id"],
            "name": span_data["name"],
            "kind": kind_value,
            "startTimeUnixNano": _to_unix_nano(span_data.get("start_time")),
            "endTimeUnixNano": _to_unix_nano(span_data.get("end_time")),
            "attributes": attributes,
            "status": status,
        }
        parent = span_data.get("parent_span_id")
        if parent:
            span["parentSpanId"] = parent
        events = []
        for event in span_data.get("events") or []:
            events.append(
                {
                    "timeUnixNano": _to_unix_nano(event.get("time")),
                    "name": event.get("name", ""),
                    "attributes": [
                        {"key": key, "value": _otlp_any_value(value)}
                        for key, value in (event.get("attributes") or {}).items()
                    ],
                }
            )
        if events:
            span["events"] = events
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {
                                "key": "service.name",
                                "value": {
                                    "stringValue": span_data.get(
                                        "service_name", "ryo"
                                    )
                                },
                            }
                        ]
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "ryo.observability", "version": "1.0.0"},
                            "spans": [span],
                        }
                    ],
                }
            ]
        }

    def export(self, span_data: dict[str, Any]) -> None:
        if not self.endpoint:
            return
        payload = json.dumps(
            self.build_payload(span_data), ensure_ascii=False
        ).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response.read()
            with self._lock:
                self.exported += 1
        except Exception as exc:
            with self._lock:
                self.failed += 1
                self.last_error = str(exc)[:300]
            logger.warning("Falha ao exportar span OTLP: %s", exc)


class _NoopSpanContext:
    def __init__(self) -> None:
        self.span: Span | None = None

    def __enter__(self) -> Span:
        return Span(
            name="noop",
            trace_id="0" * 32,
            span_id="0" * 16,
            parent_span_id=None,
            service_name="noop",
        )

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _SpanScope:
    def __init__(
        self,
        tracer: "Tracer",
        span: Span,
        token: contextvars.Token[Span | None],
    ) -> None:
        self._tracer = tracer
        self.span = span
        self._token = token

    def __enter__(self) -> Span:
        return self.span

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc is not None:
                self.span.set_status(SPAN_STATUS_ERROR, str(exc))
            self.span.finish()
        finally:
            _current_span.reset(self._token)
            self._tracer._export(self.span)
        return False


class Tracer:
    """Criador de spans com contexto assíncrono/thread-safe por contextvars."""

    def __init__(
        self,
        *,
        service_name: str = "ryo",
        enabled: bool = True,
        memory_exporter: MemorySpanExporter | None = None,
        exporters: list[Any] | None = None,
    ) -> None:
        self.service_name = service_name or "ryo"
        self.enabled = bool(enabled)
        self.memory_exporter = memory_exporter or MemorySpanExporter()
        self.exporters = list(exporters or [])

    def _export(self, span: Span) -> None:
        data = span.to_dict()
        try:
            self.memory_exporter.export(data)
        except Exception:
            logger.debug("Falha no exporter em memória", exc_info=True)
        for exporter in self.exporters:
            try:
                exporter.export(data)
            except Exception:
                logger.debug("Falha no exporter de tracing", exc_info=True)

    def start_as_current_span(
        self,
        name: str,
        *,
        kind: SpanKind = SpanKind.INTERNAL,
        attributes: dict[str, Any] | None = None,
        traceparent: str | None = None,
    ) -> _SpanScope:
        if not self.enabled:
            return _NoopSpanContext()  # type: ignore[return-value]
        parent = _current_span.get()
        parent_span_id: str | None = None
        trace_id: str | None = None
        if traceparent:
            parsed = parse_traceparent(traceparent)
            if parsed:
                trace_id, parent_span_id = parsed
        if parent is not None and traceparent is None:
            trace_id = parent.trace_id
            parent_span_id = parent.span_id
        if trace_id is None:
            remote = _remote_parent.get()
            if remote:
                trace_id = remote[0]
                parent_span_id = remote[1]
        span = Span(
            name=name,
            trace_id=trace_id or _new_trace_id(),
            span_id=_new_span_id(),
            parent_span_id=parent_span_id,
            service_name=self.service_name,
            kind=kind,
            attributes=attributes,
        )
        token = _current_span.set(span)
        return _SpanScope(self, span, token)

    def record_point_span(
        self,
        name: str,
        *,
        attributes: dict[str, Any] | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
        status: str = SPAN_STATUS_OK,
        error: str = "",
    ) -> Span | None:
        if not self.enabled:
            return None
        with self.start_as_current_span(name, kind=kind, attributes=attributes) as span:
            span.set_status(status, error)
        return span


_default_tracer = Tracer(
    service_name="ryo",
    enabled=False,
    memory_exporter=MemorySpanExporter(max_spans=200),
)
_tracer_lock = threading.RLock()


def get_tracer() -> Tracer:
    return _default_tracer


def set_default_tracer(tracer: Tracer) -> None:
    global _default_tracer
    with _tracer_lock:
        _default_tracer = tracer


@contextmanager
def tracer_scope(tracer: Tracer) -> Iterator[Tracer]:
    """Troca temporariamente o tracer global (útil em testes)."""
    global _default_tracer
    with _tracer_lock:
        previous = _default_tracer
        _default_tracer = tracer
    try:
        yield tracer
    finally:
        with _tracer_lock:
            _default_tracer = previous
