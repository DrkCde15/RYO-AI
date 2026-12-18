from __future__ import annotations

import logging
import math
from typing import Any, Callable, Sequence

from core.exceptions import RerankerUnavailableError
from core.knowledge.bm25 import tokenize

logger = logging.getLogger(__name__)

DEFAULT_CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-min(value, 60.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(value, -60.0))
    return z / (1.0 + z)


class LexicalReranker:
    """Reranker lexical determinístico (cobertura de termos + TF normalizado).

    É usado quando não há cross-encoder disponível. Não é apresentado como
    reranker semântico: o campo ``reranker`` indica ``"lexical"``.
    """

    backend_name = "lexical"

    def __init__(self, text_key: str = "content") -> None:
        self._text_key = text_key

    def rerank(
        self,
        query: str,
        results: Sequence[dict[str, Any]],
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        if not results:
            return []
        query_tokens = set(tokenize(query))
        total_query = max(1, len(query_tokens))
        scored: list[dict[str, Any]] = []
        for result in results:
            item = dict(result)
            content = str(item.get(self._text_key, ""))
            tokens = tokenize(content)
            token_set = set(tokens)
            coverage = len(query_tokens & token_set) / total_query if query_tokens else 0.0
            tf_hits = sum(1 for token in tokens if token in query_tokens)
            tf_factor = tf_hits / (tf_hits + 1.0) if tf_hits else 0.0
            old_score = item.get("score")
            try:
                old_score = float(old_score) if old_score is not None else 0.0
            except (TypeError, ValueError):
                old_score = 0.0
            old_score = max(0.0, min(1.0, old_score))
            lexical = 0.75 * coverage + 0.25 * tf_factor
            final = 0.7 * lexical + 0.3 * old_score
            item["rerank_score"] = round(lexical, 6)
            item["score"] = round(final, 6)
            item["reranker"] = self.backend_name
            scored.append(item)
        scored.sort(key=lambda item: (-item["score"], str(item.get("id", ""))))
        if top_k is not None:
            return scored[: max(0, int(top_k))]
        return scored


class CrossEncoderReranker:
    """Reranker semântico via ``sentence_transformers.CrossEncoder``."""

    backend_name = "cross-encoder"

    def __init__(
        self,
        model_name: str = DEFAULT_CROSS_ENCODER_MODEL,
        *,
        scorer: Callable[[str, list[str]], Sequence[float]] | None = None,
        text_key: str = "content",
    ) -> None:
        self.model_name = model_name
        self._scorer = scorer
        self._model: Any = None
        self._text_key = text_key

    def _load(self) -> None:
        if self._model is not None or self._scorer is not None:
            return
        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:
            raise RerankerUnavailableError(
                "sentence-transformers não está instalado; cross-encoder "
                f"({self.model_name}) indisponível. Instale com: "
                "pip install sentence-transformers"
            ) from exc
        try:
            self._model = CrossEncoder(self.model_name)
        except Exception as exc:
            raise RerankerUnavailableError(
                f"Falha ao carregar cross-encoder {self.model_name!r}: {exc}"
            ) from exc

    def rerank(
        self,
        query: str,
        results: Sequence[dict[str, Any]],
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        if not results:
            return []
        if self._scorer is not None:
            raw_scores = self._scorer(
                query, [str(r.get(self._text_key, "")) for r in results]
            )
        else:
            self._load()
            pairs = [(query, str(r.get(self._text_key, ""))) for r in results]
            raw_scores = self._model.predict(pairs)
        if hasattr(raw_scores, "tolist"):
            raw_scores = raw_scores.tolist()
        scores = [float(s) for s in raw_scores]
        if len(scores) != len(results):
            raise RerankerUnavailableError(
                f"Cross-encoder retornou {len(scores)} scores para {len(results)} resultados."
            )
        scored: list[dict[str, Any]] = []
        for result, raw in zip(results, scores):
            item = dict(result)
            normalized = _sigmoid(raw) if raw < 0 or raw > 1 else raw
            normalized = max(0.0, min(1.0, normalized))
            item["rerank_score"] = round(normalized, 6)
            item["score"] = round(normalized, 6)
            item["reranker"] = self.backend_name
            scored.append(item)
        scored.sort(key=lambda item: (-item["score"], str(item.get("id", ""))))
        if top_k is not None:
            return scored[: max(0, int(top_k))]
        return scored


class Reranker:
    """Fachada de reranking: cross-encoder quando disponível, lexical senão."""

    def __init__(
        self,
        *,
        enabled: bool | None = None,
        model_name: str | None = None,
        cross_encoder: CrossEncoderReranker | None = None,
        lexical: LexicalReranker | None = None,
        require_cross_encoder: bool = False,
    ) -> None:
        if enabled is None:
            try:
                from core.config import get_settings

                settings = get_settings()
                enabled = bool(getattr(settings, "rag_reranker_enabled", True))
                model_name = model_name or getattr(
                    settings, "rag_reranker_model", DEFAULT_CROSS_ENCODER_MODEL
                )
            except Exception:
                enabled = True
                model_name = model_name or DEFAULT_CROSS_ENCODER_MODEL
        self.enabled = bool(enabled)
        self._cross = cross_encoder or CrossEncoderReranker(
            model_name or DEFAULT_CROSS_ENCODER_MODEL
        )
        self._lexical = lexical or LexicalReranker()
        self._require_cross = require_cross_encoder

    def rerank(
        self,
        query: str,
        results: Sequence[dict[str, Any]],
        top_k: int | None = None,
    ) -> list[dict[str, Any]]:
        if not results:
            return []
        if not self.enabled:
            output: list[dict[str, Any]] = []
            for item in results:
                copied = dict(item)
                copied.setdefault("reranker", "disabled")
                output.append(copied)
            return output
        try:
            return self._cross.rerank(query, results, top_k=top_k)
        except Exception as exc:
            if self._require_cross:
                if isinstance(exc, RerankerUnavailableError):
                    raise
                raise RerankerUnavailableError(str(exc)) from exc
            logger.debug("Cross-encoder indisponível; usando reranker lexical: %s", exc)
            return self._lexical.rerank(query, results, top_k=top_k)
