"""API do Workflow Builder: CRUD, validação DAG, execução e histórico."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from api.middleware import require_permission
from api.schemas import (
    MessageResponse,
    WorkflowCreateRequest,
    WorkflowResponse,
    WorkflowRunResponse,
    WorkflowUpdateRequest,
    WorkflowValidateRequest,
    WorkflowValidationResponse,
    error_responses,
)
from core.exceptions import WorkflowError
from core.workflow.service import WorkflowNotFoundError, WorkflowValidationError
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
        return container.resolve("workflow_service")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Workflow service indisponível") from exc


def _steps_payload(req) -> list[dict]:
    return [step.model_dump() for step in req.steps]


def _ensure_access(record: dict, username: str) -> None:
    if record.get("username") == username or is_admin(username):
        return
    raise HTTPException(status_code=403, detail="Acesso negado a este workflow")


def _record_or_404(service, workflow_id: str, username: str) -> dict:
    try:
        record = service.get_record(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _ensure_access(record, username)
    return record


def _validation_http(exc: WorkflowValidationError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


@router.get(
    "",
    response_model=list[WorkflowResponse],
    responses=error_responses(401, 403, 503),
)
def list_workflows(
    username: str = Depends(require_permission("workflows", "read")),
):
    service = _get_service()
    return service.list_workflows(username, include_all=is_admin(username))


@router.post(
    "/validate",
    response_model=WorkflowValidationResponse,
    responses=error_responses(401, 403, 422, 503),
)
def validate_workflow(
    req: WorkflowValidateRequest,
    username: str = Depends(require_permission("workflows", "read")),
):
    service = _get_service()
    return service.validate_definition(
        name=req.name,
        description=req.description,
        steps=_steps_payload(req),
    )


@router.post(
    "",
    response_model=WorkflowResponse,
    responses=error_responses(400, 401, 403, 422, 503),
)
def create_workflow(
    req: WorkflowCreateRequest,
    username: str = Depends(require_permission("workflows", "write")),
):
    service = _get_service()
    try:
        workflow = service.create_workflow(
            username,
            name=req.name,
            description=req.description,
            steps=_steps_payload(req),
        )
    except WorkflowValidationError as exc:
        audit_log(
            username=username,
            action="workflow_create",
            resource="workflows",
            details=str(exc)[:300],
            status="error",
        )
        raise _validation_http(exc) from exc
    audit_log(
        username=username,
        action="workflow_create",
        resource="workflows",
        resource_id=workflow["id"],
        details=workflow["name"],
        status="success",
    )
    return workflow


@router.get(
    "/{workflow_id}",
    response_model=WorkflowResponse,
    responses=error_responses(401, 403, 404, 503),
)
def get_workflow(
    workflow_id: str,
    username: str = Depends(require_permission("workflows", "read")),
):
    service = _get_service()
    _record_or_404(service, workflow_id, username)
    try:
        return service.get_workflow(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put(
    "/{workflow_id}",
    response_model=WorkflowResponse,
    responses=error_responses(400, 401, 403, 404, 422, 503),
)
def update_workflow(
    workflow_id: str,
    req: WorkflowUpdateRequest,
    username: str = Depends(require_permission("workflows", "write")),
):
    service = _get_service()
    _record_or_404(service, workflow_id, username)
    try:
        workflow = service.update_workflow(
            workflow_id,
            name=req.name,
            description=req.description,
            steps=_steps_payload(req),
        )
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowValidationError as exc:
        audit_log(
            username=username,
            action="workflow_update",
            resource="workflows",
            resource_id=workflow_id,
            details=str(exc)[:300],
            status="error",
        )
        raise _validation_http(exc) from exc
    audit_log(
        username=username,
        action="workflow_update",
        resource="workflows",
        resource_id=workflow_id,
        details=workflow["name"],
        status="success",
    )
    return workflow


@router.delete(
    "/{workflow_id}",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 404, 503),
)
def delete_workflow(
    workflow_id: str,
    username: str = Depends(require_permission("workflows", "write")),
):
    service = _get_service()
    _record_or_404(service, workflow_id, username)
    try:
        service.delete_workflow(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit_log(
        username=username,
        action="workflow_delete",
        resource="workflows",
        resource_id=workflow_id,
        status="success",
    )
    return {"message": "Workflow removido"}


@router.post(
    "/{workflow_id}/run",
    response_model=WorkflowRunResponse,
    responses=error_responses(401, 403, 404, 500, 503),
)
def run_workflow(
    workflow_id: str,
    username: str = Depends(require_permission("workflows", "execute")),
):
    service = _get_service()
    _record_or_404(service, workflow_id, username)
    try:
        run = service.run_workflow(workflow_id)
    except WorkflowNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowError as exc:
        audit_log(
            username=username,
            action="workflow_run",
            resource="workflows",
            resource_id=workflow_id,
            details=str(exc)[:300],
            status="error",
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    audit_log(
        username=username,
        action="workflow_run",
        resource="workflows",
        resource_id=workflow_id,
        details=f"run={run['id']} status={run['status']}",
        status="success" if run["status"] == "completed" else "error",
    )
    return run


@router.get(
    "/{workflow_id}/runs",
    response_model=list[WorkflowRunResponse],
    responses=error_responses(401, 403, 404, 503),
)
def list_workflow_runs(
    workflow_id: str,
    username: str = Depends(require_permission("workflows", "read")),
):
    service = _get_service()
    _record_or_404(service, workflow_id, username)
    return service.list_runs(workflow_id)
