from __future__ import annotations

from typing import Any, Sequence


class ContextBuilder:
    """Monta contexto citável dentro de um orçamento de caracteres/tokens.

    Cada trecho inclui ``[Fonte: <filename>#<chunk>]``. Trechos que não
    couberem no orçamento são cortados ou omitidos, nunca excedendo
    ``max_chars``.
    """

    def __init__(self, *, max_chars: int = 4000, max_chunks: int | None = None,
                 separator: str = "\n\n---\n\n") -> None:
        self.max_chars = max(1, int(max_chars))
        self.max_chunks = max_chunks
        self.separator = separator

    @staticmethod
    def citation_for(result: dict[str, Any]) -> str:
        metadata = result.get("metadata") or {}
        filename = (
            metadata.get("filename")
            or metadata.get("original_name")
            or metadata.get("doc_id")
            or "desconhecido"
        )
        chunk_index = metadata.get("chunk_index")
        if chunk_index is not None:
            return f"{filename}#{chunk_index}"
        doc_id = metadata.get("doc_id") or metadata.get("document_id")
        if doc_id and str(doc_id) != str(filename):
            return f"{filename}#doc:{doc_id}"
        return str(filename)

    def build(
        self,
        results: Sequence[dict[str, Any]],
        *,
        max_chars: int | None = None,
        max_tokens: int | None = None,
    ) -> str:
        if not results:
            return ""
        budget = max_chars if max_chars is not None else self.max_chars
        if max_tokens is not None:
            # Aproximação conservadora: ~4 caracteres por token.
            budget = min(budget, max(1, int(max_tokens) * 4))
        budget = max(1, int(budget))
        parts: list[str] = []
        used = 0
        for index, result in enumerate(results):
            if self.max_chunks is not None and index >= self.max_chunks:
                break
            citation = self.citation_for(result)
            content = str(result.get("content", "")).strip()
            block = f"[Fonte: {citation}]\n{content}"
            separator_len = len(self.separator) if parts else 0
            remaining = budget - used - separator_len
            if remaining <= 0:
                break
            if len(block) > remaining:
                if not parts:
                    # Pelo menos o primeiro bloco é cortado para caber.
                    if remaining <= len(f"[Fonte: {citation}]\n"):
                        parts.append(f"[Fonte: {citation}]\n"[:remaining])
                    else:
                        parts.append(block[:remaining])
                break
            parts.append(block)
            used += separator_len + len(block)
        return self.separator.join(parts)
