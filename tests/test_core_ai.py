"""Integration tests for Phase 3 — AI Gateway."""

import os
import sys
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _setup():
    db_path = os.path.join(tempfile.gettempdir(), "ryo_test_phase3.sqlite3")
    os.environ["SQLITE_DB_PATH"] = db_path
    os.environ["AI_PROVIDER"] = "groq"
    os.environ["API_GROQ"] = "test-key-123"
    os.environ["MODEL_NAME"] = "openai/gpt-oss-120b"
    yield
    if os.path.exists(db_path):
        os.remove(db_path)


def test_init_core_with_ai_gateway():
    from core import init_core

    c = init_core(reload_config=True)
    assert c is not None


def test_ai_gateway_services_registered():
    from core import init_core

    c = init_core(reload_config=True)
    assert c.has("aigatewaymodule")
    assert c.has("provider_registry")


def test_provider_registry_defaults():
    from core import init_core

    c = init_core(reload_config=True)
    registry = c.resolve("provider_registry")
    providers = registry.list_providers()
    assert "groq" in providers
    assert "openai" in providers
    assert "openrouter" in providers
    assert "custom" in providers


def test_env_provider_resolution():
    from core import init_core

    c = init_core(reload_config=True)
    registry = c.resolve("provider_registry")
    provider = registry.create_from_env()
    assert provider is not None
    assert provider.config.name == "groq"
    assert provider.model_name == "openai/gpt-oss-120b"


def test_custom_provider_creation():
    from core import init_core

    c = init_core(reload_config=True)
    registry = c.resolve("provider_registry")
    provider = registry.create_provider(
        "openai", "sk-test-456", "gpt-4", "https://api.openai.com/v1"
    )
    assert provider.config.name == "openai"
    assert provider.model_name == "gpt-4"
    assert provider.api_key == "sk-test-456"


def test_gateway_provider_creation():
    from core import init_core

    c = init_core(reload_config=True)
    registry = c.resolve("provider_registry")
    provider = registry.create_from_env()
    assert provider is not None
    assert provider.config.name == "groq"
    assert provider.model_name == "openai/gpt-oss-120b"


def test_gateway_status():
    from core import init_core

    c = init_core(reload_config=True)
    gateway = c.resolve("aigatewaymodule")
    status = gateway.get_status()
    assert status["disponivel"] is True
    assert status["modelo"] == "openai/gpt-oss-120b"
    assert status["provedor"] == "groq"


def test_ai_service_backward_compat():
    import ai_service

    assert ai_service.AI_PROVIDER == "groq"
    assert ai_service.MODEL_NAME == "openai/gpt-oss-120b"
    assert ai_service.brain is not None
    assert ai_service.brain.provider == "groq"


def test_gateway_uses_correct_system_prompt():
    from core.ai.gateway import _build_system_prompt

    prompt = _build_system_prompt()
    assert "RYO" in prompt
    assert "assistente tecnico" in prompt

    prompt_with_user = _build_system_prompt("testuser")
    assert "RYO" in prompt_with_user
