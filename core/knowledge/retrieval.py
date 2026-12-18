from __future__ import annotations

from typing import Any, Callable, Sequence

from core.knowledge.metrics import RetrievalMetrics
from core.knowledge.reranker import Reranker

IdResolver = Callable[[dict[str, Any]], str]
SearchFn = Callable[[str, int], list[dict[str, Any]]]
AccessFilter = Callable[[dict[str, Any]], bool]


def _default_id(doc: dict[str, Any]) -> str:
    value = doc.get("id")
    if value is None:
        value = doc.get("chunk_id")
    if value is None:
        metadata = doc.get("metadata") or {}
        value = metadata.get("id") or f"{metadata.get('doc_id', 'doc')}:{metadata.get('chunk_index', doc.get('content', '')[:32])}"
    return str(value)


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[dict[str, Any]]],
    *,
    k: int = 60,
    id_resolver: IdResolver = _default_id,
    source_names: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Fusão RRF de múltiplos rankings.

    Cada documento recebe ``sum(1 / (k + rank))`` (rank 1-based). Campos do
    documento são preservados; ``rrf_score`` e ``retrieval_sources`` são
    adicionados. Empates são resolvidos por id para determinismo.
    """
    merged: dict[str, dict[str, Any]] = {}
    scores: dict[str, float] = {}
    sources: dict[str, list[str]] = {}
    k = max(0, int(k))
    for ranking_index, ranking in enumerate(rankings):
        source = (
            source_names[ranking_index]
            if source_names is not None and ranking_index < len(source_names)
            else f"ranking_{ranking_index}"
        )
        for rank, doc in enumerate(ranking, start=1):
            doc_id = id_resolver(doc)
            entry = merged.get(doc_id)
            if entry is None:
                entry = dict(doc)
                entry.setdefault("id", doc_id)
                merged[doc_id] = entry
                scores[doc_id] = 0.0
                sources[doc_id] = []
            else:
                # Preserva campos de score específicos de cada fonte.
                for key, value in doc.items():
                    if key not in entry or key.endswith("_score"):
                        entry[key] = value
            scores[doc_id] += 1.0 / (k + rank)
            if source not in sources[doc_id]:
                sources[doc_id].append(source)
    for doc_id, entry in merged.items():
        entry["rrf_score"] = round(scores[doc_id], 8)
        entry["retrieval_sources"] = list(sources[doc_id])
    ordered = sorted(
        merged.values(),
        key=lambda item: (-item["rrf_score"], id_resolver(item)),
    )
    return ordered


class HybridRetriever:
    """Recuperador híbrido BM25 + vetorial com RRF e reranker opcional."""

    def __init__(
        self,
        *,
        lexical_search: SearchFn,
        vector_search: SearchFn | None = None,
        reranker: Reranker | None = None,
        metrics: RetrievalMetrics | None = None,
        candidate_k: int = 20,
        rrf_k: int = 60,
        id_resolver: IdResolver = _default_id,
        lexical_source_name: str = "bm25",
        vector_source_name: str = "vector",
    ) -> None:
        self._lexical_search = lexical_search
        self._vector_search = vector_search
        self._reranker = reranker
        self._metrics = metrics or RetrievalMetrics()
        self._candidate_k = max(1, int(candidate_k))
        self._rrf_k = int(rrf_k)
        self._id_resolver = id_resolver
        self._lexical_source_name = lexical_source_name
        self._vector_source_name = vector_source_name

    @property
    def metrics(self) -> RetrievalMetrics:
        return self._metrics

    def search(
        self,
        query: str,
        k: int = 5,
        *,
        access_filter: AccessFilter | None = None,
    ) -> list[dict[str, Any]]:
        import time

        started = time.perf_counter()
        k = max(1, int(k))
        candidate_limit = max(self._candidate_k, k)
        lexical_results: list[dict[str, Any]] = []
        vector_results: list[dict[str, Any]] = []
        embedding_unavailable = False
        vector_error = False
        vector_available = False

        try:
            lexical_results = self._lexical_search(query, candidate_limit) or []
        except Exception:
            lexical_results = []
        self._metrics.record_lexical()

        if self._vector_search is not None:
            try:
                vector_results = self._vector_search(query, candidate_limit) or []
                vector_available = True
            except Exception as exc:
                from core.exceptions import EmbeddingUnavailableError

                if isinstance(exc, EmbeddingUnavailableError):
                    embedding_unavailable = True
                else:
                    vector_error = True

        # ACL aplicada independentemente do backend (defesa em profundidade).
        if access_filter is not None:
            lexical_results = [r for r in lexical_results if access_filter(r)]
            vector_results = [r for r in vector_results if access_filter(r)]

        rankings: list[list[dict[str, Any]]] = []
        source_names: list[str] = []
        if lexical_results:
            rankings.append(lexical_results)
            source_names.append(self._lexical_source_name)
        if vector_results:
            rankings.append(vector_results)
            source_names.append(self._vector_source_name)

        if not rankings:
            mode = "lexical_only" if embedding_unavailable or vector_error or self._vector_search is None else "hybrid"
            latency_ms = (time.perf_counter() - started) * 1000.0
            self._metrics.record_query(
                mode=mode,
                latency_ms=latency_ms,
                results=0,
                vector_available=vector_available,
                embedding_unavailable=embedding_unavailable,
                vector_error=vector_error,
            )
            return []

        fused = reciprocal_rank_fusion(
            rankings,
            k=self._rrf_k,
            id_resolver=self._id_resolver,
            source_names=source_names,
        )
        mode = "hybrid" if len(rankings) > 1 else ("vector_only" if source_names[0] == self._vector_source_name else "lexical_only")
        if mode == "lexical_only":
            # Mantém o score original do BM25 quando só houve lexical.
            for rank, item in enumerate(fused, start=1):
                item.setdefault("score", item.get("bm25_score", 1.0 / (self._rrf_k + rank)))
                item["reranker"] = "none"
            final = fused[:k]
        else:
            for item in fused:
                # No modo híbrido/vetorial o score público é o score de fusão;
                # scores específicos (bm25_score/vector_score) são preservados.
                item["score"] = item.get("rrf_score", 0.0)
            if self._reranker is not None and self._reranker.enabled:
                reranked = self._reranker.rerank(query, fused, top_k=k)
                backend = reranked[0].get("reranker", "lexical") if reranked else "lexical"
                self._metrics.record_rerank(backend, len(reranked))
                final = reranked
            else:
                final = fused[:k]

        latency_ms = (time.perf_counter() - started) * 1000.0
        self._metrics.record_query(
            mode=mode,
            latency_ms=latency_ms,
            results=len(final),
            vector_available=vector_available,
            embedding_unavailable=embedding_unavailable,
            vector_error=vector_error,
        )
        return final
