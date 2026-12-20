"""API de observabilidade: traces, spans e métricas em memória."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware import require_permission
from api.schemas import (
    ObservabilityMetricsResponse,
    ObservabilitySummaryResponse,
    ObservabilityTracesResponse,
    error_responses,
)

router = APIRouter()


def _get_container():
    from core import get_container, init_core

    try:
        return get_container()
    except RuntimeError:
        return init_core()


def _get_module():
    container = _get_container()
    try:
        return container.resolve("observability")
    except Exception as exc:
        raise HTTPException(
            status_code=503, detail="Observabilidade indisponível"
        ) from exc


@router.get(
    "/summary",
    response_model=ObservabilitySummaryResponse,
    responses=error_responses(401, 403, 503),
)
def observability_summary(
    username: str = Depends(require_permission("observability", "read")),
):
    return _get_module().health()


@router.get(
    "/traces",
    response_model=ObservabilityTracesResponse,
    responses=error_responses(401, 403, 503),
)
def list_traces(
    trace_id: str | None = Query(default=None, max_length=64),
    name: str | None = Query(default=None, max_length=160),
    status: str | None = Query(default=None, max_length=16),
    limit: int = Query(default=100, ge=1, le=1000),
    username: str = Depends(require_permission("observability", "read")),
):
    spans = _get_module().list_spans(
        trace_id=trace_id, name=name, status=status, limit=limit
    )
    return {"trace_id": trace_id, "spans": spans, "count": len(spans)}


@router.get(
    "/traces/{trace_id}",
    response_model=ObservabilityTracesResponse,
    responses=error_responses(401, 403, 404, 503),
)
def get_trace(
    trace_id: str,
    username: str = Depends(require_permission("observability", "read")),
):
    spans = _get_module().get_trace(trace_id)
    if not spans:
        raise HTTPException(status_code=404, detail="Trace não encontrado")
    return {"trace_id": trace_id, "spans": spans, "count": len(spans)}


@router.get(
    "/metrics",
    response_model=ObservabilityMetricsResponse,
    responses=error_responses(401, 403, 503),
)
def observability_metrics(
    username: str = Depends(require_permission("observability", "read")),
):
    metrics = _get_module().metrics_snapshot()
    return {"metrics": metrics, "count": len(metrics)}
