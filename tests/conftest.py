"""Stubs minimos para dependencias ausentes em ambientes de CI.

Em uma instalacao normal (`pip install -r requirements.txt`) nada disso e
usado: os imports reais sao encontrados e os stubs nao sao registrados.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import types

try:
    import pydantic_settings  # noqa: F401
except ImportError:
    _settings_stub = types.ModuleType("pydantic_settings")

    class SettingsConfigDict(dict):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

    class BaseSettings:
        secret_key = "test-secret"
        api_token = ""
        access_token_expire_days = 7
        ai_provider = "groq"
        api_groq = ""
        api_openai = ""
        model_name = "openai/gpt-oss-120b"
        groq_base_url = "https://api.groq.com/openai/v1"
        groq_timeout = 30
        fallback_provider = ""
        use_local_models = False
        local_chat_model = "Qwen/Qwen3-4B-Instruct"
        local_code_model = "Qwen/Qwen2.5-Coder-3B-Instruct"
        local_vision_model = "Qwen/Qwen2.5-VL-3B-Instruct"
        local_embedding_model = "intfloat/multilingual-e5-small"
        local_device = "auto"
        local_dtype = "auto"
        local_max_new_tokens = 1024
        local_temperature = 0.7
        sqlite_db_path = ""
        ryo_db_path = ""
        github_token = ""
        gitlab_token = ""
        gitlab_url = ""
        cors_origins = ""
        mcp_token = ""
        mcp_allow_anonymous = False
        sandbox_allow_local = False

        def __init__(self, **kwargs):
            # O stub precisa imitar o pydantic: env var sobrepoe o default
            # declarado em Settings (que e "" para secret_key).
            for nome in dir(type(self)):
                if nome.startswith("_") or nome == "model_config":
                    continue
                if callable(getattr(type(self), nome)):
                    continue
                valor_env = os.getenv(nome.upper())
                if valor_env is not None:
                    setattr(self, nome, valor_env)
            if not getattr(self, "secret_key", ""):
                self.secret_key = "test-secret"
            self.__dict__.update(kwargs)

    _settings_stub.BaseSettings = BaseSettings
    _settings_stub.SettingsConfigDict = SettingsConfigDict
    sys.modules["pydantic_settings"] = _settings_stub


try:
    import jose  # noqa: F401
except ImportError:
    _jose_stub = types.ModuleType("jose")

    class JWTError(Exception):
        pass

    def _b64(data: dict) -> str:
        return base64.urlsafe_b64encode(
            json.dumps(data, default=str).encode("utf-8")
        ).rstrip(b"=").decode("ascii")

    def _sign(signing: str, key: str) -> str:
        return base64.urlsafe_b64encode(
            hmac.new(key.encode("utf-8"), signing.encode("utf-8"), hashlib.sha256).digest()
        ).rstrip(b"=").decode("ascii")

    class _JWT:
        @staticmethod
        def encode(payload: dict, key: str, algorithm: str = "HS256") -> str:
            signing = f"{_b64({'alg': algorithm, 'typ': 'JWT'})}.{_b64(payload)}"
            return f"{signing}.{_sign(signing, key)}"

        @staticmethod
        def decode(token: str, key: str, algorithms=None) -> dict:
            try:
                signing, assinatura = token.rsplit(".", 1)
                if not hmac.compare_digest(assinatura, _sign(signing, key)):
                    raise JWTError("assinatura invalida")
                payload = signing.split(".")[1]
                payload += "=" * (-len(payload) % 4)
                return json.loads(base64.urlsafe_b64decode(payload))
            except JWTError:
                raise
            except Exception as exc:
                raise JWTError(str(exc)) from exc

    _jose_stub.JWTError = JWTError
    _jose_stub.jwt = _JWT
    sys.modules["jose"] = _jose_stub


def _registrar_stub_mcp() -> None:
    _mcp = types.ModuleType("mcp")
    _mcp_server = types.ModuleType("mcp.server")
    _fastmcp = types.ModuleType("mcp.server.fastmcp")
    _mcpserver = types.ModuleType("mcp.server.mcpserver")

    class FastMCP:
        """Stub que registra ferramentas sem iniciar transporte."""

        def __init__(self, nome: str):
            self.nome = nome
            self.ferramentas: dict = {}

        def tool(self):
            def decorator(func):
                self.ferramentas[func.__name__] = func
                return func
            return decorator

        def run(self, **kwargs):
            return None

    _fastmcp.FastMCP = FastMCP
    _mcpserver.MCPServer = FastMCP
    _mcp.server = _mcp_server
    _mcp_server.fastmcp = _fastmcp
    _mcp_server.mcpserver = _mcpserver
    sys.modules["mcp"] = _mcp
    sys.modules["mcp.server"] = _mcp_server
    sys.modules["mcp.server.fastmcp"] = _fastmcp
    sys.modules["mcp.server.mcpserver"] = _mcpserver


try:
    import mcp.server.fastmcp  # noqa: F401
except ImportError:
    try:
        # mcp 2.x renomeou FastMCP para MCPServer.
        import mcp.server.mcpserver  # noqa: F401
    except ImportError:
        _registrar_stub_mcp()
