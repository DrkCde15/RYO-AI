from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable

_TOKEN_RE = re.compile(r"[0-9a-zA-ZÀ-ÖØ-öø-ÿ_]+", re.UNICODE)

_STOPWORDS = frozenset({
    "a", "o", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "nos",
    "nas", "um", "uma", "uns", "umas", "para", "por", "com", "sem", "que",
    "se", "ao", "aos", "as", "os", "ou", "and", "or", "the", "of", "to", "in",
    "is", "it", "for", "on", "at", "an", "be", "are",
})


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def tokenize(text: str, *, remove_stopwords: bool = True) -> list[str]:
    """Tokenização Unicode minúscula, sem acentos e com stopwords básicas."""
    if not text:
        return []
    normalized = _strip_accents(str(text).lower())
    tokens = _TOKEN_RE.findall(normalized)
    if remove_stopwords:
        tokens = [t for t in tokens if t not in _STOPWORDS]
        if not tokens:
            # Consulta composta apenas por stopwords: mantém os tokens originais
            # para não zerar a busca.
            tokens = _TOKEN_RE.findall(normalized)
    return tokens


class BM25Index:
    """BM25 Okapi puro em Python (sem dependências externas)."""

    def __init__(
        self,
        documents: Iterable[dict[str, Any]],
        *,
        id_key: str = "id",
        text_key: str = "content",
        k1: float = 1.5,
        b: float = 0.75,
    ) -> None:
        self._id_key = id_key
        self._text_key = text_key
        self._k1 = k1
        self._b = b
        self._documents: list[dict[str, Any]] = [dict(d) for d in documents]
        self._tokens: list[list[str]] = []
        self._frequencies: list[Counter[str]] = []
        self._lengths: list[int] = []
        df: Counter[str] = Counter()

        for doc in self._documents:
            tokens = tokenize(str(doc.get(text_key, "")))
            freq = Counter(tokens)
            self._tokens.append(tokens)
            self._frequencies.append(freq)
            self._lengths.append(len(tokens))
            df.update(freq.keys())

        self._n_docs = len(self._documents)
        self._avgdl = (
            sum(self._lengths) / self._n_docs if self._n_docs else 0.0
        )
        self._idf: dict[str, float] = {}
        for term, freq in df.items():
            # IDF BM25 com suavização para nunca ficar negativa.
            self._idf[term] = math.log(
                1.0 + (self._n_docs - freq + 0.5) / (freq + 0.5)
            )

    def __len__(self) -> int:
        return self._n_docs

    def _doc_id(self, doc: dict[str, Any]) -> str:
        value = doc.get(self._id_key)
        if value is None:
            value = doc.get("chunk_id") or doc.get("doc_id") or str(id(doc))
        return str(value)

    def search(
        self,
        query: str,
        k: int = 10,
        *,
        allowed_ids: set[str] | frozenset[str] | None = None,
        min_score: float = 0.0,
    ) -> list[dict[str, Any]]:
        query_tokens = tokenize(query)
        if not query_tokens or self._n_docs == 0:
            return []
        k = max(0, int(k))
        if k == 0:
            return []
        unique_query_terms = set(query_tokens)
        results: list[tuple[float, int]] = []

        for index, doc in enumerate(self._documents):
            doc_id = self._doc_id(doc)
            if allowed_ids is not None and doc_id not in allowed_ids:
                continue
            length = self._lengths[index]
            if length == 0:
                continue
            freq = self._frequencies[index]
            score = 0.0
            for term in unique_query_terms:
                tf = freq.get(term, 0)
                if not tf:
                    continue
                idf = self._idf.get(term, 0.0)
                denom = tf + self._k1 * (
                    1.0 - self._b + self._b * (length / self._avgdl if self._avgdl else 1.0)
                )
                score += idf * (tf * (self._k1 + 1.0)) / denom
            if score > min_score:
                results.append((score, index))

        results.sort(key=lambda item: (-item[0], self._doc_id(self._documents[item[1]])))
        output: list[dict[str, Any]] = []
        for score, index in results[:k]:
            doc = self._documents[index]
            enriched = dict(doc)
            enriched["bm25_score"] = round(score, 6)
            output.append(enriched)
        return output
