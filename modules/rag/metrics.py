from __future__ import annotations

from core.knowledge.metrics import RetrievalMetrics

# Métricas compartilhadas entre ingestão (DocumentProcessor) e busca
# (SemanticSearch) no fluxo RAG da API/CLI/MCP.
default_metrics = RetrievalMetrics()

__all__ = ["default_metrics", "RetrievalMetrics"]
