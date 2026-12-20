"""Módulo de observabilidade — configura tracing, métricas e pontes de eventos."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from core.events import Event, Events
from core.module import Module
from core.observability.metrics import MetricsRegistry, set_default_metrics
from core.observability.tracing import (
    JsonlSpanExporter,
    MemorySpanExporter,
    OtlpHttpExporter,
    SpanKind,
    SPAN_STATUS_ERROR,
    SPAN_STATUS_OK,
    Tracer,
    get_current_span,
    get_tracer,
    set_default_tracer,
)

logger = logging.getLogger(__name__)


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


_EVENT_NAMES = sorted(
    value
    for key, value in vars(Events).items()
    if not key.startswith("_") and isinstance(value, str)
) + [
    "tool.execution",
    "tool.approval_required",
    "tool.execution.started",
    "tool.execution.deduplicated",
]


class ObservabilityModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._tracer: Tracer | None = None
        self._metrics: MetricsRegistry | None = None
        self._lock = threading.RLock()
        self._exporters: list[Any] = []

    @property
    def tracer(self) -> Tracer:
        assert self._tracer is not None
        return self._tracer

    @property
    def metrics(self) -> MetricsRegistry:
        assert self._metrics is not None
        return self._metrics

    @property
    def enabled(self) -> bool:
        return bool(self._tracer and self._tracer.enabled)

    def init(self) -> None:
        settings = self.container.settings
        enabled = _as_bool(getattr(settings, "observability_enabled", True), True)
        service_name = str(
            getattr(settings, "observability_service_name", "") or "ryo-api"
        )
        max_spans = _as_int(
            getattr(settings, "observability_max_spans", 1000), 1000
        )
        max_series = _as_int(
            getattr(settings, "observability_max_metric_series", 1000), 1000
        )
        exporter_setting = str(
            getattr(settings, "observability_exporter", "memory") or "memory"
        )
        jsonl_path = str(getattr(settings, "observability_jsonl_path", "") or "")
        otlp_endpoint = str(
            getattr(settings, "observability_otlp_endpoint", "") or ""
        )

        exporters: list[Any] = []
        tokens = {
            token.strip().lower()
            for token in exporter_setting.split(",")
            if token.strip()
        }
        if "jsonl" in tokens and jsonl_path:
            exporters.append(JsonlSpanExporter(jsonl_path))
        if "otlp" in tokens and otlp_endpoint:
            exporters.append(OtlpHttpExporter(otlp_endpoint))

        memory = MemorySpanExporter(max_spans=max(1, max_spans))
        tracer = Tracer(
            service_name=service_name,
            enabled=enabled,
            memory_exporter=memory,
            exporters=exporters,
        )
        metrics = MetricsRegistry(enabled=enabled, max_series=max_series)

        self._tracer = tracer
        self._metrics = metrics
        self._exporters = exporters
        set_default_tracer(tracer)
        set_default_metrics(metrics)

        self.container.register("observability", self)
        self.container.register("observability_module", self)
        self.container.register("tracer", tracer)
        self.container.register("metrics", metrics)

        if enabled:
            for event_name in _EVENT_NAMES:
                try:
                    self.container.event_bus.subscribe(event_name, self._on_event)
                except Exception:
                    logger.debug("Não foi possível assinar evento %s", event_name)

        logger.info(
            "Observability initialized (enabled=%s, service=%s, exporters=%d)",
            enabled,
            service_name,
            len(exporters),
        )

    def start(self) -> None:
        if self.enabled:
            self.metrics.set_gauge("observability_enabled", 1.0)
        logger.debug("Observability module started")

    def stop(self) -> None:
        logger.debug("Observability module stopped")

    # ------------------------------------------------------------------
    # Ponte de eventos do EventBus
    # ------------------------------------------------------------------
    def _on_event(self, event: Event) -> None:
        if not self.enabled:
            return
        try:
            data = {
                key: value
                for key, value in (event.data or {}).items()
                if key
                not in {
                    "content",
                    "result",
                    "objective",
                    "observation",
                    "args",
                    "prompt",
                    "response",
                }
            }
            self.metrics.inc("events_total", 1.0, {"name": event.name})
            current = get_current_span()
            if current is not None:
                current.add_event(event.name, data)
                return
            # Eventos sem span ativo viram spans pontuais de domínio.
            with self.tracer.start_as_current_span(
                f"event.{event.name}",
                kind=SpanKind.INTERNAL,
                attributes=data,
            ) as span:
                span.set_status(SPAN_STATUS_OK)
        except Exception:
            logger.debug("Falha ao instrumentar evento %s", event.name, exc_info=True)

    # ------------------------------------------------------------------
    # Consultas usadas pela API
    # ------------------------------------------------------------------
    def list_spans(
        self,
        *,
        trace_id: str | None = None,
        name: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not self._tracer:
            return []
        return self._tracer.memory_exporter.get_spans(
            trace_id=trace_id, name=name, status=status, limit=limit
        )

    def get_trace(self, trace_id: str) -> list[dict[str, Any]]:
        return self.list_spans(trace_id=trace_id, limit=1000)

    def metrics_snapshot(self) -> list[dict[str, Any]]:
        if not self._metrics:
            return []
        return self._metrics.snapshot()

    def clear(self) -> None:
        if self._tracer:
            self._tracer.memory_exporter.clear()
        if self._metrics:
            self._metrics.clear()

    @property
    def exporter_summary(self) -> str:
        if not self._tracer:
            return "memory"
        names = ["memory"]
        for exporter in self._exporters:
            names.append(exporter.__class__.__name__)
        return ",".join(names)

    def health(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "service_name": self.tracer.service_name if self._tracer else "",
            "spans_buffered": self.tracer.memory_exporter.count()
            if self._tracer
            else 0,
            "metrics_series": len(self.metrics_snapshot()),
            "exporters": self.exporter_summary,
        }

    @staticmethod
    def now_monotonic() -> float:
        return time.monotonic()
