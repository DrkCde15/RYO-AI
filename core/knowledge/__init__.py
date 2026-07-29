"""Knowledge — enhanced RAG pipeline for RYO.

Layers:
  embedder.py     — EmbeddingService (sentence-transformers with fallback)
  chunker.py      — Semantic chunking (paragraphs, sentences)
  vector_store.py — ChromaDB wrapper with multi-collection + custom embeddings
  rag.py          — RAG pipeline with reranking + context formatting
"""

from core.knowledge.chunker import chunk_by_paragraphs, chunk_by_sentences
from core.knowledge.embedder import EmbeddingService
from core.knowledge.rag import RAGService
from core.knowledge.vector_store import VectorStore

__all__ = [
    "chunk_by_paragraphs",
    "chunk_by_sentences",
    "EmbeddingService",
    "RAGService",
    "VectorStore",
]
