from __future__ import annotations

import re
from typing import Any


def _normalize_paragraph(text: str) -> str:
    return re.sub(r"[ \t\f\v]+", " ", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _split_long_text(text: str, max_chars: int, overlap: int) -> list[str]:
    """Divide um parágrafo maior que ``max_chars`` preservando palavras."""
    words = text.split()
    if not words:
        return []
    pieces: list[str] = []
    current: list[str] = []
    current_len = 0

    def flush() -> None:
        nonlocal current, current_len
        if current:
            pieces.append(" ".join(current))
            current = []
            current_len = 0

    for word in words:
        if len(word) > max_chars:
            flush()
            start = 0
            step = max(1, max_chars - max(0, min(overlap, max_chars - 1)))
            while start < len(word):
                pieces.append(word[start:start + max_chars])
                if start + max_chars >= len(word):
                    break
                start += step
            continue
        extra = len(word) + (1 if current else 0)
        if current_len + extra > max_chars:
            previous = " ".join(current)
            flush()
            if overlap > 0 and len(previous) > overlap:
                tail = previous[-overlap:]
                # Só aproveita a cauda se ainda couber com a próxima palavra.
                if len(tail) + 1 + len(word) <= max_chars:
                    current = [tail]
                    current_len = len(tail)
            extra = len(word) + (1 if current else 0)
        current.append(word)
        current_len += extra
    flush()
    return pieces


def chunk_by_paragraphs(
    text: str,
    max_chars: int = 1000,
    overlap: int = 100,
) -> list[dict[str, Any]]:
    """Chunking que respeita parágrafos.

    Parágrafos são preservados como unidades; parágrafos consecutivos são
    agrupados enquanto couberem em ``max_chars``. Para textos sem quebras de
    parágrafo, divide por palavras com sobreposição opcional.
    """
    if not text or not _normalize_paragraph(text):
        return []
    max_chars = max(1, int(max_chars))
    overlap = max(0, min(int(overlap), max_chars - 1))

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [
        _normalize_paragraph(p)
        for p in re.split(r"\n\s*\n", normalized)
        if p and p.strip()
    ]
    if not paragraphs:
        paragraphs = [_normalize_paragraph(normalized)]

    pieces: list[str] = []
    for paragraph in paragraphs:
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
        else:
            pieces.extend(_split_long_text(paragraph, max_chars, overlap))

    chunks: list[dict[str, Any]] = []
    buffer = ""
    cursor = 0
    for piece in pieces:
        if not buffer:
            buffer = piece
        elif len(buffer) + 1 + len(piece) <= max_chars:
            buffer += " " + piece
        else:
            chunks.append({"content": buffer, "start": cursor})
            cursor += max(0, len(buffer) - overlap)
            tail = ""
            if overlap > 0 and len(buffer) > overlap:
                candidate = buffer[-overlap:]
                if len(candidate) + 1 + len(piece) <= max_chars:
                    tail = candidate
            buffer = f"{tail} {piece}".strip() if tail else piece
    if buffer:
        chunks.append({"content": buffer, "start": cursor})

    for index, chunk in enumerate(chunks):
        chunk["index"] = index
    return chunks


def chunk_by_sentences(text: str, max_sentences: int = 10, overlap_sentences: int = 2) -> list[dict[str, Any]]:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    sentences = [s.strip() for s in sentences if s.strip()]
    if not sentences:
        return []

    chunks: list[dict[str, Any]] = []
    start = 0
    while start < len(sentences):
        end = start + max_sentences
        chunk_sentences = sentences[start:end]
        chunks.append({
            "content": " ".join(chunk_sentences),
            "index": len(chunks),
            "sentence_start": start,
        })
        start += max_sentences - overlap_sentences if overlap_sentences < max_sentences else 1

    return chunks
