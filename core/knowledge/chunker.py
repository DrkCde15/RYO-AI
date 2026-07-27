from __future__ import annotations

import re
from typing import Any


def chunk_by_paragraphs(text: str, max_chars: int = 1000, overlap: int = 100) -> list[dict[str, Any]]:
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []

    paragraphs = re.split(r"\n\s*\n", text)
    chunks: list[dict[str, Any]] = []
    buffer = ""
    buffer_start = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(buffer) + len(para) + 1 <= max_chars:
            if buffer:
                buffer += " "
            buffer += para
        else:
            if buffer:
                chunks.append({"content": buffer, "start": buffer_start})
            buffer_start += len(buffer) + 1
            buffer = para
            if len(buffer) > max_chars:
                chunks.append({"content": buffer[:max_chars], "start": buffer_start})
                buffer = buffer[max_chars:]
                buffer_start += max_chars

    if buffer:
        chunks.append({"content": buffer, "start": buffer_start})

    if overlap and len(chunks) > 1:
        merged = [chunks[0]]
        for c in chunks[1:]:
            if len(merged[-1]["content"]) + len(c["content"]) <= max_chars + overlap:
                merged[-1]["content"] += " " + c["content"]
            else:
                merged.append(c)
        chunks = merged

    for i, c in enumerate(chunks):
        c["index"] = i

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
