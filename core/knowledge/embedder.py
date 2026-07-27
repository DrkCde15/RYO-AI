from __future__ import annotations

import logging
from typing import Any

from core.config import get_settings

logger = logging.getLogger(__name__)


class EmbeddingService:
    def __init__(self, model_name: str = "") -> None:
        self.model_name = model_name or ""
        if not self.model_name:
            try:
                self.model_name = get_settings().local_embedding_model
            except Exception:
                self.model_name = "intfloat/multilingual-e5-small"
        self._model: Any = None
        self._dims: int = 384

    @property
    def dimensions(self) -> int:
        return self._dims

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name)
            self._dims = self._model.get_sentence_embedding_dimension()
            logger.info("Loaded embedding model: %s (%d dims)", self.model_name, self._dims)
        except ImportError:
            logger.warning("sentence-transformers not installed, using fallback embedder")
            self._model = _HashEmbedder()
            self._dims = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        self._load()
        if isinstance(self._model, _HashEmbedder):
            return self._model(texts)
        embeddings = self._model.encode(texts, show_progress_bar=False)
        return [e.tolist() for e in embeddings]

    def embed_query(self, text: str) -> list[float]:
        return self.embed([text])[0]


class _HashEmbedder:
    def __call__(self, texts: list[str]) -> list[list[float]]:
        import hashlib
        result = []
        for text in texts:
            h = hashlib.md5(text.encode())
            vec = [ord(c) / 255.0 for c in h.hexdigest()[:16]]
            while len(vec) < 384:
                vec.extend(vec[: min(16, 384 - len(vec))])
            result.append(vec[:384])
        return result
