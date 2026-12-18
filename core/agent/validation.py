"""Validação de argumentos de ferramentas.

Suporta JSON Schema completo via ``jsonschema`` quando a ferramenta declara
``ToolSpec.input_schema``. Para ferramentas legadas (apenas descrições em
``parameters``), valida o contrato mínimo: argumentos devem ser um objeto,
parâmetros obrigatórios declarados em ``required_parameters`` devem existir e
nenhum parâmetro desconhecido é aceito quando ``input_schema`` está presente.
"""

from __future__ import annotations

from typing import Any

from core.agent.errors import ToolValidationError
from core.agent.tool import ToolSpec


def schema_from_parameters(
    parameters: dict[str, str],
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Gera um JSON Schema simples a partir do mapa de descrições legado."""
    properties = {name: {"type": "string", "description": desc} for name, desc in parameters.items()}
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": True,
        "description": "Argumentos aceitos pela ferramenta.",
    }
    if required:
        schema["required"] = list(required)
    return schema


def validate_tool_args(spec: ToolSpec, args: dict[str, Any] | None) -> dict[str, Any]:
    """Valida e devolve os argumentos normalizados.

    Levanta ``ToolValidationError`` com mensagens legíveis em caso de falha.
    """
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolValidationError(
            f"Argumentos de {spec.name!r} devem ser um objeto JSON, "
            f"recebido {type(args).__name__}."
        )

    if spec.input_schema is not None:
        try:
            import jsonschema
        except ImportError as exc:
            raise ToolValidationError(
                "jsonschema não instalado; validação de schema indisponível."
            ) from exc

        validator = jsonschema.Draft202012Validator(spec.input_schema)
        errors = sorted(validator.iter_errors(args), key=lambda e: list(e.absolute_path))
        if errors:
            first = errors[0]
            path = ".".join(str(part) for part in first.absolute_path) or "<raiz>"
            raise ToolValidationError(
                f"Argumentos inválidos para {spec.name!r} em {path}: {first.message}"
            )
        return args

    for required in spec.required_parameters:
        if required not in args or args[required] in (None, ""):
            raise ToolValidationError(
                f"Parametro obrigatorio ausente para {spec.name!r}: {required}."
            )
    return args
