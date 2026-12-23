"""Configuração de provedor, chave de API e modelo pelo Settings do desktop.

As credenciais do usuário são armazenadas criptografadas em ``ai_credentials``
(``memory.salvar_credenciais_ia``) e têm precedência sobre as variáveis de
ambiente em ``ProviderRegistry.resolve(username)``. A chave nunca é devolvida
em claro pela API: apenas uma máscara com os últimos 4 caracteres.
"""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Depends, HTTPException

from api.middleware import require_permission
from api.schemas import (
    AISettingsResponse,
    AISettingsStatus,
    AISettingsUpdateRequest,
    AIProviderOption,
    MessageResponse,
    error_responses,
)
from core.ai.registry import _DEFAULT_PROVIDERS
from modules.audit.logger import audit_log

logger = logging.getLogger(__name__)
router = APIRouter()

PROVIDER_LABELS = {
    "groq": "Groq",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "custom": "Personalizado (OpenAI-compatible)",
}


def _mask_key(key: str) -> str:
    visible = key[-4:] if len(key) >= 4 else "***"
    return f"••••{visible}"


def _env_key_for(provider: str) -> str:
    config = _DEFAULT_PROVIDERS.get(provider)
    if config is None or not config.api_key_env:
        return ""
    return (os.getenv(config.api_key_env) or os.getenv("API_KEY") or "").strip()


def _env_status() -> AISettingsStatus:
    from core.config import Settings

    settings = Settings()
    provider = (settings.ai_provider or "groq").strip().lower()
    config = _DEFAULT_PROVIDERS.get(provider) or _DEFAULT_PROVIDERS["groq"]
    key = _env_key_for(provider)
    return AISettingsStatus(
        provider=provider,
        model_name=settings.model_name or config.default_model,
        base_url=config.base_url or None,
        has_api_key=bool(key),
        api_key_masked=None,
        source="env",
    )


def _user_status(username: str) -> AISettingsStatus | None:
    from memory import obter_credenciais_ia

    creds = obter_credenciais_ia(username)
    if not creds:
        return None
    return AISettingsStatus(
        provider=creds["provider"],
        model_name=creds.get("model_name") or "",
        base_url=creds.get("base_url") or None,
        has_api_key=True,
        api_key_masked=_mask_key(creds["api_key"]),
        source="user",
    )


@router.get(
    "",
    response_model=AISettingsResponse,
    responses=error_responses(401, 403, 500),
)
def get_ai_settings(
    username: str = Depends(require_permission("chat", "read")),
):
    user_creds = _user_status(username)
    active = user_creds or _env_status()
    providers = [
        AIProviderOption(
            name=name,
            label=PROVIDER_LABELS.get(name, name),
            default_model=config.default_model,
            base_url=config.base_url,
            api_key_env=config.api_key_env,
            configured=bool(_env_key_for(name))
            or bool(user_creds and user_creds.provider == name),
        )
        for name, config in _DEFAULT_PROVIDERS.items()
    ]
    return AISettingsResponse(providers=providers, active=active)


@router.put(
    "",
    response_model=AISettingsStatus,
    responses=error_responses(400, 401, 403, 422, 500),
)
def save_ai_settings(
    req: AISettingsUpdateRequest,
    username: str = Depends(require_permission("chat", "send")),
):
    config = _DEFAULT_PROVIDERS.get(req.provider)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Provedor não suportado: {req.provider}")

    base_url = req.base_url or config.base_url or None
    if req.provider == "custom" and not base_url:
        raise HTTPException(status_code=400, detail="Informe a base_url do provedor personalizado")

    from memory import salvar_credenciais_ia

    salvar_credenciais_ia(username, req.provider, req.api_key, req.model_name, base_url)
    audit_log(
        username=username,
        action="ai_settings_update",
        resource="ai_settings",
        details=f"Provedor: {req.provider} · Modelo: {req.model_name}",
        status="success",
    )
    return AISettingsStatus(
        provider=req.provider,
        model_name=req.model_name,
        base_url=base_url,
        has_api_key=True,
        api_key_masked=_mask_key(req.api_key),
        source="user",
    )


@router.delete(
    "",
    response_model=MessageResponse,
    responses=error_responses(401, 403, 500),
)
def delete_ai_settings(
    username: str = Depends(require_permission("chat", "send")),
):
    from memory import remover_credenciais_ia

    remover_credenciais_ia(username)
    audit_log(
        username=username,
        action="ai_settings_delete",
        resource="ai_settings",
        status="success",
    )
    return {"message": "Credenciais de IA removidas; usando configuração do ambiente."}
