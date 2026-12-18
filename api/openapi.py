"""Personalização do schema OpenAPI do RYO.

O FastAPI não inclui modelos que aparecem apenas em respostas
``text/event-stream`` (SSE). Este módulo registra os modelos de eventos SSE
em ``components.schemas`` e preserva os ``$ref`` declarados nas rotas de
stream, além de manter o schema determinístico para exportação.
"""

from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from api.schemas import SSE_EVENT_MODELS


def _register_model(components: dict[str, Any], model: type) -> None:
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    nested = schema.pop("$defs", {})
    for name, definition in nested.items():
        components.setdefault(name, definition)
    components.setdefault(model.__name__, schema)


def _replace_refs(node: Any, old_ref: str, new_ref: str) -> None:
    """Troca ``old_ref`` por ``new_ref`` recursivamente em um schema OpenAPI."""
    if isinstance(node, dict):
        if node.get("$ref") == old_ref:
            node["$ref"] = new_ref
        for value in node.values():
            _replace_refs(value, old_ref, new_ref)
    elif isinstance(node, list):
        for value in node:
            _replace_refs(value, old_ref, new_ref)


def _canonicalize_validation_errors(schema: dict[str, Any]) -> None:
    """Alinha respostas 422 automáticas ao modelo ValidationErrorResponse.

    O FastAPI gera ``HTTPValidationError``/``ValidationError`` para parâmetros
    de rota/query, enquanto os endpoints com ``error_responses(422)`` usam o
    modelo canônico ``ValidationErrorResponse``/``ValidationIssue``. Unifica
    as referências e remove os componentes legados para que o contrato tenha
    um único formato de erro de validação.
    """
    legacy_ref = "#/components/schemas/HTTPValidationError"
    canonical_ref = "#/components/schemas/ValidationErrorResponse"
    for path_item in schema.get("paths", {}).values():
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            _replace_refs(operation, legacy_ref, canonical_ref)
    components = schema.get("components", {}).get("schemas", {})
    components.pop("HTTPValidationError", None)
    components.pop("ValidationError", None)


def custom_openapi(app: FastAPI) -> Callable[[], dict[str, Any]]:
    def build() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema

        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
            tags=app.openapi_tags,
            servers=app.servers,
        )
        components = schema.setdefault("components", {}).setdefault("schemas", {})
        for model in SSE_EVENT_MODELS:
            _register_model(components, model)

        # Remove o content application/json vazio que o FastAPI adiciona por
        # padrão em rotas SSE quando há text/event-stream declarado.
        for path_item in schema.get("paths", {}).values():
            for operation in path_item.values():
                if not isinstance(operation, dict):
                    continue
                responses = operation.get("responses") or {}
                for response in responses.values():
                    content = response.get("content") or {}
                    if (
                        "text/event-stream" in content
                        and "application/json" in content
                        and content["application/json"].get("schema") == {}
                    ):
                        del content["application/json"]

        _canonicalize_validation_errors(schema)

        # Determinismo: ordena componentes por nome para diffs estáveis.
        schema["components"]["schemas"] = dict(sorted(components.items()))
        app.openapi_schema = schema
        return schema

    return build


def install_openapi(app: FastAPI) -> None:
    app.openapi = custom_openapi(app)  # type: ignore[method-assign]
