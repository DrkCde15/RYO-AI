from __future__ import annotations

import threading
import time
from collections import Counter
from typing import Any


class RetrievalMetrics:
    """Métricas thread-safe de recuperação."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.queries = 0
        self.lexical_queries = 0
        self.vector_queries = 0
        self.hybrid_queries = 0
        self.lexical_only_queries = 0
        self.embedding_unavailable = 0
        self.vector_errors = 0
        self.rerank_calls = 0
        self.rerank_cross_encoder = 0
        self.rerank_lexical = 0
        self.results_returned = 0
        self.total_latency_ms = 0.0
        self.modes: Counter[str] = Counter()
        self.ingestions = 0
        self.duplicate_ingestions = 0
        self.reindex_runs = 0
        self.reindexed_chunks = 0
        self.embedded_chunks = 0

    def record_query(
        self,
        *,
        mode: str,
        latency_ms: float,
        results: int,
        vector_available: bool,
        embedding_unavailable: bool = False,
        vector_error: bool = False,
    ) -> None:
        with self._lock:
            self.queries += 1
            self.modes[mode] += 1
            self.total_latency_ms += max(0.0, float(latency_ms))
            self.results_returned += int(results)
            if vector_available:
                self.vector_queries += 1
            if mode == "lexical_only":
                self.lexical_only_queries += 1
            if mode == "hybrid":
                self.hybrid_queries += 1
            if embedding_unavailable:
                self.embedding_unavailable += 1
            if vector_error:
                self.vector_errors += 1

    def record_lexical(self, count: int = 1) -> None:
        with self._lock:
            self.lexical_queries += count

    def record_rerank(self, backend: str, results: int = 0) -> None:
        with self._lock:
            self.rerank_calls += 1
            if backend == "cross-encoder":
                self.rerank_cross_encoder += 1
            else:
                self.rerank_lexical += 1

    def record_ingestion(self, *, duplicate: bool = False, chunks: int = 0, embedded: int = 0) -> None:
        with self._lock:
            self.ingestions += 1
            if duplicate:
                self.duplicate_ingestions += 1
            self.embedded_chunks += int(embedded)

    def record_reindex(self, chunks: int) -> None:
        with self._lock:
            self.reindex_runs += 1
            self.reindexed_chunks += int(chunks)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            avg_latency = (
                self.total_latency_ms / self.queries if self.queries else 0.0
            )
            avg_results = (
                self.results_returned / self.queries if self.queries else 0.0
            )
            return {
                "queries": self.queries,
                "lexical_queries": self.lexical_queries,
                "vector_queries": self.vector_queries,
                "hybrid_queries": self.hybrid_queries,
                "lexical_only_queries": self.lexical_only_queries,
                "embedding_unavailable": self.embedding_unavailable,
                "vector_errors": self.vector_errors,
                "rerank_calls": self.rerank_calls,
                "rerank_cross_encoder": self.rerank_cross_encoder,
                "rerank_lexical": self.rerank_lexical,
                "results_returned": self.results_returned,
                "avg_results": round(avg_results, 3),
                "avg_latency_ms": round(avg_latency, 3),
                "modes": dict(self.modes),
                "ingestions": self.ingestions,
                "duplicate_ingestions": self.duplicate_ingestions,
                "embedded_chunks": self.embedded_chunks,
                "reindex_runs": self.reindex_runs,
                "reindexed_chunks": self.reindexed_chunks,
            }


class RetrievalTimer:
    """Context manager simples para medir latência de consultas."""

    def __init__(self) -> None:
        self.started = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "RetrievalTimer":
        self.started = time.perf_counter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self.started) * 1000.0
