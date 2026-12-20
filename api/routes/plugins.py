"""API do Marketplace e ciclo de vida de plugins."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from api.middleware import require_permission
from api.schemas import (
    MessageResponse,
    PluginCatalogEntry,
    PluginInstallationResponse,
    PluginInstallRequest,
    error_responses,
)
from core.plugin.errors import (
    PluginCapabilityError,
    PluginCompatibilityError,
    PluginError,
    PluginLoadError,
    PluginManifestError,
    PluginNotFoundError,
    PluginSecurityError,
    PluginStateError,
)
from modules.audit.logger import audit_log

router = APIRouter()


def _get_manager():
    from core import get_container, init_core

    try:
        container = get_container()
    except RuntimeError:
        container = init_core()
    try:
        return container.resolve("plugin_manager")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Gerenciador de plugins indisponível") from exc


def _status_for(exc: PluginError) -> int:
    if isinstance(exc, PluginNotFoundError):
        return 404
    if isinstance(exc, PluginCompatibilityError):
        return 409
    if isinstance(exc, PluginStateError):
        if "desabilitada" in str(exc).lower():
            return 503
        return 409
    if isinstance(
        exc,
        (
            PluginManifestError,
            PluginSecurityError,
            PluginLoadError,
            PluginCapabilityError,
        ),
    ):
        return 400
    return 400


def _run_plugin_action(
    username: str,
    action: str,
    plugin_id: str,
    callback,
    *,
    audit_success: bool = True,
):
    try:
        result = callback()
    except PluginError as exc:
        audit_log(
            username=username,
            action=action,
            resource="plugins",
            resource_id=plugin_id,
            details=str(exc)[:300],
            status="denied" if isinstance(exc, PluginCapabilityError) else "error",
        )
        raise HTTPException(status_code=_status_for(exc), detail=str(exc)) from exc
    if audit_success:
        audit_log(
            username=username,
            action=action,
            resource="plugins",
            resource_id=plugin_id,
            details="ok",
            status="success",
        )
    return result


@router.get(
    "/catalog",
    response_model=list[PluginCatalogEntry],
    responses=error_responses(400, 401, 403),
)
def list_catalog(
    query: str = Query(default="", max_length=120),
    capability: str | None = Query(default=None, max_length=64),
    username: str = Depends(require_permission("plugins", "read")),
):
    manager = _get_manager()
    try:
        return manager.catalog(query=query, capability=capability)
    except PluginError as exc:
        raise HTTPException(status_code=_status_for(exc), detail=str(exc)) from exc


@router.get(
    "/installed",
    response_model=list[PluginInstallationResponse],
    responses=error_responses(401, 403),
)
def list_installed(
    username: str = Depends(require_permission("plugins", "read")),
):
    return _get_manager().list_installed()


@router.get(
    "/installed/{plugin_id}",
    response_model=PluginInstallationResponse,
    responses=error_responses(401, 403, 404),
)
def get_installed(
    plugin_id: str,
    username: str = Depends(require_permission("plugins", "read")),
):
    manager = _get_manager()
    try:
        return manager.get_installed(plugin_id)
    except PluginError as exc:
        raise HTTPException(status_code=_status_for(exc), detail=str(exc)) from exc


@router.post(
    "/install",
    response_model=PluginInstallationResponse,
    responses=error_responses(400, 401, 403, 409, 422, 503),
)
def install_plugin(
    req: PluginInstallRequest,
    username: str = Depends(require_permission("plugins", "manage")),
):
    manager = _get_manager()
    return _run_plugin_action(
        username,
        "plugin_install",
        req.plugin_id,
        lambda: manager.install(
            req.plugin_id,
            username,
            version=req.version,
            enable=req.enable,
        ),
    )


@router.post(
    "/{plugin_id}/enable",
    response_model=PluginInstallationResponse,
    responses=error_responses(400, 401, 403, 404, 409, 503),
)
def enable_plugin(
    plugin_id: str,
    username: str = Depends(require_permission("plugins", "manage")),
):
    manager = _get_manager()
    return _run_plugin_action(
        username,
        "plugin_enable",
        plugin_id,
        lambda: manager.enable(plugin_id, username),
    )


@router.post(
    "/{plugin_id}/disable",
    response_model=PluginInstallationResponse,
    responses=error_responses(401, 403, 404, 409),
)
def disable_plugin(
    plugin_id: str,
    username: str = Depends(require_permission("plugins", "manage")),
):
    manager = _get_manager()
    return _run_plugin_action(
        username,
        "plugin_disable",
        plugin_id,
        lambda: manager.disable(plugin_id, username),
    )


@router.delete(
    "/{plugin_id}",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 404, 409),
)
def uninstall_plugin(
    plugin_id: str,
    username: str = Depends(require_permission("plugins", "manage")),
):
    manager = _get_manager()
    _run_plugin_action(
        username,
        "plugin_uninstall",
        plugin_id,
        lambda: manager.uninstall(plugin_id, username),
    )
    return {"message": "Plugin desinstalado"}
