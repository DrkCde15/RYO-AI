from __future__ import annotations

import math
from typing import Any, Sequence


def recall_at_k(relevant: set[str], retrieved: Sequence[str], k: int) -> float:
    """Recall@k: proporção dos itens relevantes encontrados no top-k."""
    if not relevant:
        return 0.0
    top_k = list(retrieved)[: max(0, int(k))]
    hits = sum(1 for doc_id in top_k if doc_id in relevant)
    return hits / len(relevant)


def mrr(relevant: set[str], retrieved: Sequence[str]) -> float:
    """Mean Reciprocal Rank para uma única consulta."""
    if not relevant:
        return 0.0
    for rank, doc_id in enumerate(retrieved, start=1):
        if doc_id in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(relevant: set[str], retrieved: Sequence[str], k: int) -> float:
    """nDCG@k com relevância binária."""
    if not relevant:
        return 0.0
    k = max(0, int(k))
    top_k = list(retrieved)[:k]
    dcg = 0.0
    for rank, doc_id in enumerate(top_k, start=1):
        if doc_id in relevant:
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(relevant), k)
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    if idcg == 0.0:
        return 0.0
    return dcg / idcg


def evaluate_retrieval(
    cases: Sequence[dict[str, Any]],
    *,
    k: int = 5,
) -> dict[str, float]:
    """Avalia um conjunto de casos ``{"relevant": set, "retrieved": list}``."""
    if not cases:
        return {"recall@k": 0.0, "mrr": 0.0, "ndcg@k": 0.0}
    recall = 0.0
    reciprocal = 0.0
    ndcg = 0.0
    for case in cases:
        relevant = set(case.get("relevant", []))
        retrieved = list(case.get("retrieved", []))
        recall += recall_at_k(relevant, retrieved, k)
        reciprocal += mrr(relevant, retrieved)
        ndcg += ndcg_at_k(relevant, retrieved, k)
    n = len(cases)
    return {
        "recall@k": round(recall / n, 6),
        "mrr": round(reciprocal / n, 6),
        "ndcg@k": round(ndcg / n, 6),
    }
