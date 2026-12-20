"""Métricas leves em memória (contadores, gauges e histogramas)."""

from __future__ import annotations

import threading
from typing import Any


def _labels_key(labels: dict[str, Any] | None) -> tuple[tuple[str, str], ...]:
    if not labels:
        return ()
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


class MetricsRegistry:
    """Registro thread-safe com cardinalidade limitada e saída Prometheus."""

    def __init__(self, *, enabled: bool = True, max_series: int = 1000) -> None:
        self.enabled = bool(enabled)
        self.max_series = max(1, int(max_series))
        self._lock = threading.RLock()
        self._series: dict[
            tuple[str, tuple[tuple[str, str], ...]], dict[str, Any]
        ] = {}

    def _get_or_create(
        self,
        name: str,
        labels: dict[str, Any] | None,
        kind: str,
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        key = (str(name), _labels_key(labels))
        with self._lock:
            entry = self._series.get(key)
            if entry is not None:
                return entry
            if len(self._series) >= self.max_series:
                return None
            entry = {
                "name": str(name),
                "type": kind,
                "labels": dict(key[1]),
            }
            if kind == "histogram":
                entry.update(
                    {
                        "count": 0,
                        "sum": 0.0,
                        "min": None,
                        "max": None,
                    }
                )
            else:
                entry["value"] = 0.0
            self._series[key] = entry
            return entry

    def inc(
        self,
        name: str,
        value: float = 1.0,
        labels: dict[str, Any] | None = None,
    ) -> None:
        entry = self._get_or_create(name, labels, "counter")
        if entry is None:
            return
        with self._lock:
            entry["value"] += float(value)

    def set_gauge(
        self,
        name: str,
        value: float,
        labels: dict[str, Any] | None = None,
    ) -> None:
        entry = self._get_or_create(name, labels, "gauge")
        if entry is None:
            return
        with self._lock:
            entry["value"] = float(value)

    def observe(
        self,
        name: str,
        value: float,
        labels: dict[str, Any] | None = None,
    ) -> None:
        entry = self._get_or_create(name, labels, "histogram")
        if entry is None:
            return
        numeric = float(value)
        with self._lock:
            entry["count"] += 1
            entry["sum"] += numeric
            entry["min"] = numeric if entry["min"] is None else min(entry["min"], numeric)
            entry["max"] = numeric if entry["max"] is None else max(entry["max"], numeric)

    def clear(self) -> None:
        with self._lock:
            self._series.clear()

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            entries = [dict(entry) for entry in self._series.values()]
        for entry in entries:
            if entry["type"] == "histogram":
                count = int(entry["count"])
                entry["avg"] = entry["sum"] / count if count else 0.0
        entries.sort(
            key=lambda item: (
                item["name"],
                sorted(item["labels"].items()),
            )
        )
        return entries

    def get(
        self, name: str, labels: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        key = (str(name), _labels_key(labels))
        with self._lock:
            entry = self._series.get(key)
            if entry is None:
                return None
            copied = dict(entry)
        if copied["type"] == "histogram":
            count = int(copied["count"])
            copied["avg"] = copied["sum"] / count if count else 0.0
        return copied

    def prometheus_text(self) -> str:
        lines: list[str] = []
        for entry in self.snapshot():
            name = entry["name"]
            metric_type = entry["type"]
            labels = entry["labels"]
            label_text = ""
            if labels:
                label_text = "{" + ",".join(
                    f'{key}="{value}"' for key, value in sorted(labels.items())
                ) + "}"
            if metric_type == "histogram":
                lines.append(f"{name}_count{label_text} {int(entry['count'])}")
                lines.append(f"{name}_sum{label_text} {entry['sum']}")
            else:
                lines.append(f"{name}{label_text} {entry['value']}")
        return "\n".join(lines) + ("\n" if lines else "")


_default_metrics = MetricsRegistry(enabled=False, max_series=200)
_metrics_lock = threading.RLock()


def get_metrics() -> MetricsRegistry:
    return _default_metrics


def set_default_metrics(metrics: MetricsRegistry) -> None:
    global _default_metrics
    with _metrics_lock:
        _default_metrics = metrics
