"""Centralized configuration for RYO platform.

Reads .env once via pydantic-settings and provides typed settings
to all modules. Backward compatible — existing os.getenv() calls
continue to work independently.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Sem valor padrao seguro: SECRET_KEY deve ser configurada explicitamente.
    secret_key: str = ""
    api_token: str = ""
    access_token_expire_days: int = 7

    ai_provider: str = "groq"
    api_groq: str = ""
    api_openai: str = ""
    model_name: str = "openai/gpt-oss-120b"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_timeout: int = 30
    fallback_provider: str = ""

    # RAG (Fase 1.3)
    rag_reranker_enabled: bool = True
    rag_reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    rag_max_context_chars: int = 4000
    rag_candidate_k: int = 20
    rag_rrf_k: int = 60

    # Model Router / resiliência (Fase 1.4)
    ai_cache_enabled: bool = False
    ai_cache_ttl_seconds: int = 300
    ai_cache_max_entries: int = 128
    ai_retry_base_delay: float = 0.5
    ai_retry_max_delay: float = 8.0
    ai_retry_max_attempts: int = 3
    ai_circuit_failure_threshold: int = 3
    ai_circuit_recovery_seconds: float = 30.0
    ai_health_check_ttl_seconds: float = 60.0
    ai_max_concurrency: int = 8

    use_local_models: bool = False
    local_chat_model: str = "Qwen/Qwen3-4B-Instruct"
    local_code_model: str = "Qwen/Qwen2.5-Coder-3B-Instruct"
    local_vision_model: str = "Qwen/Qwen2.5-VL-3B-Instruct"
    local_embedding_model: str = "intfloat/multilingual-e5-small"
    local_device: str = "auto"
    local_dtype: str = "auto"
    local_max_new_tokens: int = 1024
    local_temperature: float = 0.7

    sqlite_db_path: str = ""
    ryo_db_path: str = ""

    github_token: str = ""
    gitlab_token: str = ""
    gitlab_url: str = ""

    # Infraestrutura (consumida por API, MCP e sandbox)
    cors_origins: str = ""
    mcp_token: str = ""
    mcp_allow_anonymous: bool = False
    sandbox_allow_local: bool = False

    # Fase 4 — Plugin SDK / Marketplace
    plugins_allow_code: bool = False
    plugins_dir: str = ""
    plugins_builtin_dir: str = ""

    # Fase 4 — Scheduler persistente
    scheduler_poll_interval_seconds: float = 1.0
    scheduler_max_workers: int = 4

    # Fase 4 — Observabilidade / OpenTelemetry
    observability_enabled: bool = True
    observability_service_name: str = "ryo-api"
    observability_exporter: str = "memory"
    observability_jsonl_path: str = ""
    observability_otlp_endpoint: str = ""
    observability_max_spans: int = 1000
    observability_max_metric_series: int = 1000


_settings: Optional[Settings] = None


def load_settings(reload: bool = False) -> Settings:
    """Load (or reload) the application configuration.

    Idempotent after the first call unless *reload* is True.
    """
    global _settings
    if _settings is None or reload:
        load_dotenv()
        _settings = Settings()
    return _settings


def get_settings() -> Settings:
    """Return the cached Settings singleton.

    Raises RuntimeError if load_settings() has not been called yet.
    """
    if _settings is None:
        raise RuntimeError(
            "Settings not loaded. Call core.init_core() or load_settings() first."
        )
    return _settings
