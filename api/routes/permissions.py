from fastapi import APIRouter, HTTPException, Depends

from api.middleware import get_current_user, require_permission
from api.schemas import (
    MessageResponse,
    Permission,
    PermissionAssign,
    PermissionCheckResponse,
    PermissionCreate,
    PermissionCreated,
    Role,
    RoleAssign,
    RoleCreate,
    RoleCreated,
    RolePermission,
    UserPermission,
    UserRole,
    error_responses,
)
from modules.permissions.rbac import (
    create_role,
    get_role,
    list_roles,
    create_permission,
    list_permissions,
    assign_role_to_user,
    remove_role_from_user,
    get_user_roles,
    get_user_permissions,
    user_has_permission,
    assign_permission_to_role,
    get_role_permissions,
    seed_default_data,
)
from modules.audit.logger import audit_log

router = APIRouter()


@router.get("/roles", response_model=list[Role], responses=error_responses(401, 403))
async def list_all_roles(username: str = Depends(require_permission("admin", "roles"))):
    return list_roles()


@router.post(
    "/roles",
    response_model=RoleCreated,
    responses=error_responses(401, 403, 422),
)
async def create_new_role(
    req: RoleCreate,
    username: str = Depends(require_permission("admin", "roles")),
):
    return create_role(req.name, req.description)


@router.get(
    "/roles/{role_id}",
    response_model=Role,
    responses=error_responses(401, 403, 404),
)
async def get_role_by_id(
    role_id: str,
    username: str = Depends(require_permission("admin", "roles")),
):
    role = get_role(role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Papel não encontrado")
    return role


@router.get(
    "/roles/{role_id}/permissions",
    response_model=list[RolePermission],
    responses=error_responses(401, 403),
)
async def list_role_permissions(
    role_id: str,
    username: str = Depends(require_permission("admin", "roles")),
):
    return get_role_permissions(role_id)


@router.get(
    "/permissions",
    response_model=list[Permission],
    responses=error_responses(401, 403),
)
async def list_all_permissions(
    username: str = Depends(require_permission("admin", "roles")),
):
    return list_permissions()


@router.post(
    "/permissions",
    response_model=PermissionCreated,
    responses=error_responses(401, 403, 422),
)
async def create_new_permission(
    req: PermissionCreate,
    username: str = Depends(require_permission("admin", "roles")),
):
    return create_permission(req.resource, req.action, req.description)


@router.post(
    "/assign",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 422),
)
async def assign_role(
    req: RoleAssign,
    username: str = Depends(require_permission("admin", "roles")),
):
    assign_role_to_user(req.username, req.role_id, granted_by=username)
    audit_log(username, "assign_role", resource="permissions", details=f"{req.username} -> {req.role_id}")
    return {"message": "Papel atribuído com sucesso"}


@router.delete(
    "/assign",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 422),
)
async def unassign_role(
    req: RoleAssign,
    username: str = Depends(require_permission("admin", "roles")),
):
    remove_role_from_user(req.username, req.role_id)
    audit_log(username, "remove_role", resource="permissions", details=f"{req.username} -> {req.role_id}")
    return {"message": "Papel removido com sucesso"}


@router.post(
    "/assign-permission",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 422),
)
async def assign_permission_to_role_route(
    req: PermissionAssign,
    username: str = Depends(require_permission("admin", "roles")),
):
    assign_permission_to_role(req.role_id, req.permission_id)
    return {"message": "Permissão atribuída ao papel"}


@router.get(
    "/users/{target_user}/roles",
    response_model=list[UserRole],
    responses=error_responses(401, 403),
)
async def user_roles(
    target_user: str,
    username: str = Depends(require_permission("admin", "users")),
):
    return get_user_roles(target_user)


@router.get(
    "/users/{target_user}/permissions",
    response_model=list[UserPermission],
    responses=error_responses(401, 403),
)
async def user_permissions(
    target_user: str,
    username: str = Depends(require_permission("admin", "users")),
):
    return get_user_permissions(target_user)


@router.get(
    "/check",
    response_model=PermissionCheckResponse,
    responses=error_responses(401),
)
async def check_permission(
    resource: str,
    action: str,
    username: str = Depends(get_current_user),
):
    return {"has_permission": user_has_permission(username, resource, action)}


@router.post(
    "/seed",
    response_model=MessageResponse,
    responses=error_responses(401, 403),
)
async def seed_data(username: str = Depends(require_permission("admin", "roles"))):
    seed_default_data()
    return {"message": "Dados default populados"}
