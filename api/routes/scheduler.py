"""API do scheduler persistente: jobs, execução manual e histórico."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from api.middleware import require_permission
from api.schemas import (
    MessageResponse,
    SchedulerHealthResponse,
    SchedulerJobCreateRequest,
    SchedulerJobResponse,
    SchedulerJobRunResponse,
    SchedulerJobUpdateRequest,
    error_responses,
)
from core.exceptions import WorkflowError
from core.scheduler.errors import (
    SchedulerJobNotFoundError,
    SchedulerJobStateError,
    SchedulerValidationError,
)
from core.workflow.service import WorkflowNotFoundError
from modules.audit.logger import audit_log
from modules.permissions.rbac import is_admin

router = APIRouter()


def _get_container():
    from core import get_container, init_core

    try:
        return get_container()
    except RuntimeError:
        return init_core()


def _get_service():
    container = _get_container()
    try:
        return container.resolve("scheduler_service")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Scheduler indisponível") from exc


def _get_workflow_service():
    container = _get_container()
    try:
        return container.resolve("workflow_service")
    except Exception:
        return None


def _ensure_workflow_access(workflow_id: str, username: str) -> None:
    service = _get_workflow_service()
    if service is None:
        raise HTTPException(status_code=503, detail="Workflow service indisponível")
    try:
        record = service.get_record(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowError as exc:
        raise HTTPException(status_code=400, detail=f"Workflow inválido: {exc}") from exc
    if record.get("username") != username and not is_admin(username):
        raise HTTPException(status_code=403, detail="Acesso negado a este workflow")


def _ensure_job_access(record: dict, username: str) -> None:
    if record.get("username") == username or is_admin(username):
        return
    raise HTTPException(status_code=403, detail="Acesso negado a este job")


def _job_record_or_404(service, job_id: str, username: str) -> dict:
    try:
        record = service.get_job_record(job_id)
    except SchedulerJobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _ensure_job_access(record, username)
    return record


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SchedulerJobNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SchedulerJobStateError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SchedulerValidationError):
        return HTTPException(status_code=400, detail=str(exc))
    raise exc


@router.get(
    "/jobs",
    response_model=list[SchedulerJobResponse],
    responses=error_responses(401, 403, 503),
)
def list_jobs(
    username: str = Depends(require_permission("scheduler", "read")),
):
    service = _get_service()
    if is_admin(username):
        return service.list_jobs()
    return service.list_jobs_for_user(username)


@router.post(
    "/jobs",
    response_model=SchedulerJobResponse,
    responses=error_responses(400, 401, 403, 404, 422, 503),
)
def create_job(
    req: SchedulerJobCreateRequest,
    username: str = Depends(require_permission("scheduler", "manage")),
):
    service = _get_service()
    payload = dict(req.payload or {})
    if req.workflow_id:
        payload["workflow_id"] = req.workflow_id
    workflow_id = str(payload.get("workflow_id") or "").strip()
    if req.job_type == "workflow":
        if not workflow_id:
            raise HTTPException(
                status_code=400, detail="workflow_id é obrigatório para jobs de workflow"
            )
        _ensure_workflow_access(workflow_id, username)
    try:
        job = service.create_job(
            username,
            name=req.name,
            job_type=req.job_type,
            payload=payload,
            schedule_kind=req.schedule_kind,
            cron_expression=req.cron_expression,
            interval_seconds=req.interval_seconds,
            run_at=req.run_at,
            enabled=req.enabled,
        )
    except (SchedulerValidationError, SchedulerJobStateError) as exc:
        audit_log(
            username=username,
            action="scheduler_job_create",
            resource="scheduler",
            details=str(exc)[:300],
            status="error",
        )
        raise _map_error(exc) from exc
    audit_log(
        username=username,
        action="scheduler_job_create",
        resource="scheduler",
        resource_id=job["id"],
        details=job["name"],
        status="success",
    )
    return job


@router.get(
    "/jobs/{job_id}",
    response_model=SchedulerJobResponse,
    responses=error_responses(401, 403, 404, 503),
)
def get_job(
    job_id: str,
    username: str = Depends(require_permission("scheduler", "read")),
):
    service = _get_service()
    record = _job_record_or_404(service, job_id, username)
    return service.get_job(record["id"])


@router.patch(
    "/jobs/{job_id}",
    response_model=SchedulerJobResponse,
    responses=error_responses(400, 401, 403, 404, 409, 422, 503),
)
def update_job(
    job_id: str,
    req: SchedulerJobUpdateRequest,
    username: str = Depends(require_permission("scheduler", "manage")),
):
    service = _get_service()
    existing = _job_record_or_404(service, job_id, username)
    changes = req.model_dump(exclude_unset=True)
    workflow_id = changes.pop("workflow_id", None)
    if workflow_id is not None:
        _ensure_workflow_access(workflow_id, username)
        payload = dict(changes.get("payload") or existing.get("payload") or {})
        payload["workflow_id"] = workflow_id
        changes["payload"] = payload
    elif "payload" in changes and isinstance(changes["payload"], dict):
        payload_workflow = str(changes["payload"].get("workflow_id") or "").strip()
        if payload_workflow:
            _ensure_workflow_access(payload_workflow, username)
    try:
        job = service.update_job(job_id, **changes)
    except (
        SchedulerValidationError,
        SchedulerJobStateError,
        SchedulerJobNotFoundError,
    ) as exc:
        audit_log(
            username=username,
            action="scheduler_job_update",
            resource="scheduler",
            resource_id=job_id,
            details=str(exc)[:300],
            status="error",
        )
        raise _map_error(exc) from exc
    audit_log(
        username=username,
        action="scheduler_job_update",
        resource="scheduler",
        resource_id=job_id,
        details="ok",
        status="success",
    )
    return job


@router.delete(
    "/jobs/{job_id}",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 404, 409, 503),
)
def delete_job(
    job_id: str,
    username: str = Depends(require_permission("scheduler", "manage")),
):
    service = _get_service()
    _job_record_or_404(service, job_id, username)
    try:
        service.delete_job(job_id)
    except (
        SchedulerValidationError,
        SchedulerJobStateError,
        SchedulerJobNotFoundError,
    ) as exc:
        raise _map_error(exc) from exc
    audit_log(
        username=username,
        action="scheduler_job_delete",
        resource="scheduler",
        resource_id=job_id,
        status="success",
    )
    return {"message": "Job removido"}


@router.post(
    "/jobs/{job_id}/run",
    response_model=SchedulerJobRunResponse,
    responses=error_responses(400, 401, 403, 404, 409, 503),
)
def run_job_now(
    job_id: str,
    username: str = Depends(require_permission("scheduler", "manage")),
):
    service = _get_service()
    _job_record_or_404(service, job_id, username)
    try:
        run = service.run_job_now(job_id)
    except (
        SchedulerValidationError,
        SchedulerJobStateError,
        SchedulerJobNotFoundError,
    ) as exc:
        raise _map_error(exc) from exc
    audit_log(
        username=username,
        action="scheduler_job_run",
        resource="scheduler",
        resource_id=job_id,
        details=f"run={run['id']} status={run['status']}",
        status="success" if run["status"] == "success" else "error",
    )
    return run


@router.get(
    "/jobs/{job_id}/runs",
    response_model=list[SchedulerJobRunResponse],
    responses=error_responses(401, 403, 404, 503),
)
def list_job_runs(
    job_id: str,
    username: str = Depends(require_permission("scheduler", "read")),
):
    service = _get_service()
    _job_record_or_404(service, job_id, username)
    return service.list_runs(job_id)


@router.get(
    "/health",
    response_model=SchedulerHealthResponse,
    responses=error_responses(401, 403, 503),
)
def scheduler_health(
    username: str = Depends(require_permission("scheduler", "read")),
):
    return _get_service().health()
