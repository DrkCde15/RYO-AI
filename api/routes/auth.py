from fastapi import APIRouter, Depends, HTTPException

from api.schemas import (
    LoginRequest,
    MessageResponse,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UserInfo,
    VerifyTokenResponse,
    error_responses,
)
from memory import (
    autenticar_usuario,
    criar_usuario,
    criar_sessao,
    obter_session_id_por_token,
    verificar_usuario_existe,
    get_usuario_ativo,
    logout_usuario,
    verificar_token,
    verificar_autenticacao_persistente,
)
from api.middleware import get_current_user
from modules.audit.logger import audit_log

router = APIRouter()


@router.post(
    "/login",
    response_model=TokenResponse,
    responses=error_responses(401, 422),
)
async def login(req: LoginRequest):
    token, session_id = autenticar_usuario(req.username, req.password)
    if not token:
        raise HTTPException(status_code=401, detail="Credenciais inválidas")

    session_id = session_id or obter_session_id_por_token(token) or criar_sessao(req.username, token)
    audit_log(req.username, "login", resource="auth", status="success")
    return TokenResponse(token=token, session_id=session_id, username=req.username)


@router.post(
    "/register",
    response_model=RegisterResponse,
    responses=error_responses(409, 422),
)
async def register(req: RegisterRequest):
    if verificar_usuario_existe(req.username):
        raise HTTPException(status_code=409, detail="Usuário já existe")

    criar_usuario(req.username, req.password)
    token, session_id = autenticar_usuario(req.username, req.password)
    if token:
        session_id = session_id or criar_sessao(req.username, token)

    audit_log(req.username, "register", resource="auth", status="success")
    return {"message": "Conta criada com sucesso", "username": req.username}


@router.post("/logout", response_model=MessageResponse)
async def logout(
    username: str = Depends(get_current_user),
    token: str | None = None,
):
    if token and verificar_token(token) == username:
        logout_usuario(username, token)
        audit_log(username, "logout", resource="auth", status="success")
    return {"message": "Sessão encerrada"}


@router.get(
    "/me",
    response_model=UserInfo,
    responses=error_responses(401),
)
async def me(username: str | None = Depends(get_current_user)):
    if username is None:
        raise HTTPException(status_code=401, detail="Autenticação necessária")

    info = {
        "username": username,
        "active": True,
        "roles": [],
        "permissions": [],
    }

    try:
        from modules.permissions.rbac import get_user_roles, get_user_permissions

        info["roles"] = [r["name"] for r in get_user_roles(username)]
        info["permissions"] = [
            f"{p['resource']}:{p['action']}" for p in get_user_permissions(username)
        ]
    except Exception:
        pass

    return info


@router.post(
    "/verify-token",
    response_model=VerifyTokenResponse,
    responses=error_responses(401, 422),
)
async def verify_token_route(token: str):
    username = verificar_token(token)
    if not username or not verificar_autenticacao_persistente(token):
        raise HTTPException(status_code=401, detail="Token inválido ou sessão encerrada")
    return {"valid": True, "username": username}
