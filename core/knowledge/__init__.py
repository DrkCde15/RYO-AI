"""Knowledge — pipeline RAG real para o RYO.

Layers:
  embedder.py     — EmbeddingService (sentence-transformers, sem fallback hash)
  chunker.py      — chunking por parágrafos/frases
  bm25.py         — BM25 Okapi lexical
  retrieval.py    — fusão híbrida RRF (BM25 + vetorial)
  reranker.py     — cross-encoder opcional + reranker lexical explícito
  context.py      — ContextBuilder com orçamento e citações
  metrics.py      — métricas de recuperação
  evaluation.py   — recall@k, MRR, nDCG@k
  vector_store.py — ChromaDB (quando instalado) + InMemoryVectorStore
  rag.py          — RAGService (indexação, dedup, versão, ACL, reindexação)
"""

from core.knowledge.bm25 import BM25Index, tokenize
from core.knowledge.chunker import chunk_by_paragraphs, chunk_by_sentences
from core.knowledge.context import ContextBuilder
from core.knowledge.embedder import EmbeddingService
from core.knowledge.evaluation import (
    evaluate_retrieval,
    mrr,
    ndcg_at_k,
    recall_at_k,
)
from core.knowledge.metrics import RetrievalMetrics
from core.knowledge.rag import RAGService
from core.knowledge.reranker import (
    CrossEncoderReranker,
    LexicalReranker,
    Reranker,
)
from core.knowledge.retrieval import HybridRetriever, reciprocal_rank_fusion
from core.knowledge.vector_store import InMemoryVectorStore, VectorStore

__all__ = [
    "BM25Index",
    "ContextBuilder",
    "CrossEncoderReranker",
    "EmbeddingService",
    "HybridRetriever",
    "InMemoryVectorStore",
    "LexicalReranker",
    "RAGService",
    "Reranker",
    "RetrievalMetrics",
    "VectorStore",
    "chunk_by_paragraphs",
    "chunk_by_sentences",
    "evaluate_retrieval",
    "mrr",
    "ndcg_at_k",
    "reciprocal_rank_fusion",
    "recall_at_k",
    "tokenize",
]
