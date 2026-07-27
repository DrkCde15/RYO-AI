from __future__ import annotations

import logging

from core.knowledge.rag import RAGService
from core.knowledge.vector_store import VectorStore
from core.module import Module

logger = logging.getLogger(__name__)


class KnowledgeModule(Module):
    def init(self) -> None:
        self._vector_store = VectorStore()
        self._rag = RAGService(self._vector_store)
        self.container.register("vector_store", self._vector_store)
        self.container.register("rag_service", self._rag)
        logger.info("Knowledge module initialized")

    def start(self) -> None:
        try:
            count = self._vector_store.count()
            logger.info("Vector store has %d chunks", count)
        except Exception as e:
            logger.warning("Vector store not available: %s", e)
