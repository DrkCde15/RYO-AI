"""Dependencias opcionais de desktop/Windows.

Fica no raiz de proposito: se estivesse dentro de `commands/`, importar
`cli_design` -> `commands.optional` dispararia `commands/__init__.py`, que por
sua vez importa `cli_design`, gerando import circular.

O RYO roda em Linux (API, MCP, Docker), onde bibliotecas como `winapps`,
`pyautogui` ou `pyttsx3` podem nao existir. Em vez de quebrar o import de
todo o pacote `commands`, reservamos um objeto que explica o problema apenas
quando a funcionalidade for realmente usada.
"""

from __future__ import annotations

from typing import Any


class MissingDependency:
    """Substituto de um modulo opcional que falha com mensagem clara."""

    def __init__(self, nome: str, dica: str = "") -> None:
        self.nome = nome
        self.dica = dica

    def _erro(self) -> RuntimeError:
        dica = f" {self.dica}" if self.dica else ""
        return RuntimeError(
            f"Dependencia opcional '{self.nome}' nao instalada.{dica}"
        )

    def __getattr__(self, nome: str) -> Any:
        raise self._erro()

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        raise self._erro()


def opcional(nome: str, dica: str = "") -> Any:
    """Importa `nome` ou devolve um MissingDependency."""
    import importlib

    try:
        return importlib.import_module(nome)
    except ImportError:
        return MissingDependency(nome, dica)


def opcional_attr(modulo: Any, nome: str, default: Any = None) -> Any:
    """Le um atributo de um modulo opcional sem estourar MissingDependency."""
    try:
        return getattr(modulo, nome)
    except (AttributeError, RuntimeError):
        return default
