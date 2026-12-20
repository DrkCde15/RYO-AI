"""Plugin de exemplo real do Plugin SDK: ferramentas de texto."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from core.agent.tool import ToolContext
from core.plugin.sdk import PluginContext, RYOPlugin

_WORD_RE = re.compile(r"\S+")


def _require_text(args: dict[str, Any], key: str = "text") -> str:
    value = args.get(key)
    if not isinstance(value, str):
        raise ValueError(f"'{key}' deve ser uma string")
    return value


class Plugin(RYOPlugin):
    def on_activate(self, context: PluginContext) -> None:
        context.register_action(
            "word_count",
            "Conta palavras, caracteres e linhas de um texto.",
            self._word_count,
            input_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "texto analisado"}
                },
                "required": ["text"],
                "additionalProperties": False,
            },
            timeout_seconds=5.0,
        )
        context.register_action(
            "slugify",
            "Converte um texto em slug ASCII separado por hífens.",
            self._slugify,
            input_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "texto original"}
                },
                "required": ["text"],
                "additionalProperties": False,
            },
            timeout_seconds=5.0,
        )

    @staticmethod
    def _word_count(args: dict[str, Any], ctx: ToolContext) -> str:
        text = _require_text(args)
        words = len(_WORD_RE.findall(text))
        chars = len(text)
        lines = 0 if text == "" else text.count("\n") + 1
        return f"palavras={words} caracteres={chars} linhas={lines}"

    @staticmethod
    def _slugify(args: dict[str, Any], ctx: ToolContext) -> str:
        text = _require_text(args)
        normalized = unicodedata.normalize("NFKD", text)
        ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()
        return slug
