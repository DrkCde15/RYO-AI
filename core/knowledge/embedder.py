from __future__ import annotations

import logging
import math
from typing import Any, Callable, Sequence

from core.exceptions import EmbeddingUnavailableError

logger = logging.getLogger(__name__)

DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"

Encoder = Callable[[list[str]], Sequence[Sequence[float]] | Any]


def _l2_normalize(vector: Sequence[float]) -> list[float]:
    values = [float(v) for v in vector]
    norm = math.sqrt(sum(v * v for v in values))
    if norm <= 0.0:
        return values
    return [v / norm for v in values]


class EmbeddingService:
    """Serviço de embeddings reais e configurável.

    Não existe fallback por hash/MD5: se ``sentence-transformers`` não estiver
    instalado e nenhum ``encoder`` tiver sido injetado, ``embed`` levanta
    :class:`EmbeddingUnavailableError` com instrução explícita.

    O ``encoder`` injetável existe para testes e para integrações que já
    possuam um backend de embeddings (por exemplo, um servidor remoto).
    """

    def __init__(
        self,
        model_name: str = "",
        encoder: Encoder | None = None,
        *,
        dimensions: int | None = None,
        batch_size: int = 32,
        device: str | None = None,
        normalize: bool = True,
        query_prefix: str | None = None,
        passage_prefix: str | None = None,
    ) -> None:
        if not model_name:
            try:
                from core.config import get_settings

                model_name = get_settings().local_embedding_model
            except Exception:
                model_name = DEFAULT_EMBEDDING_MODEL
        self.model_name = model_name
        self._encoder: Encoder | None = encoder
        self._model: Any = None
        self._dims: int | None = dimensions
        self._batch_size = max(1, int(batch_size))
        self._device = device
        self._normalize = normalize
        self._load_error: Exception | None = None

        # Modelos E5 exigem prefixos distintos para consulta e passagem.
        is_e5 = "e5" in self.model_name.lower()
        if query_prefix is None:
            query_prefix = "query: " if is_e5 else ""
        if passage_prefix is None:
            passage_prefix = "passage: " if is_e5 else ""
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix

    @property
    def dimensions(self) -> int:
        if self._dims is None:
            self._load()
            if self._dims is None:
                raise EmbeddingUnavailableError(
                    "Dimensões de embedding indisponíveis: não foi possível carregar o modelo "
                    f"{self.model_name!r}."
                )
        return self._dims

    @property
    def version(self) -> str:
        """Versão lógica do espaço vetorial (modelo + dimensão)."""
        dims = self._dims
        if dims is None and self._model is not None:
            dims = self._infer_dims_from_model()
        suffix = f":{dims}" if dims else ""
        return f"{self.model_name}{suffix}"

    @property
    def available(self) -> bool:
        try:
            self._load()
            return True
        except EmbeddingUnavailableError:
            return False

    def _infer_dims_from_model(self) -> int | None:
        model = self._model
        if model is None:
            return None
        getter = getattr(model, "get_sentence_embedding_dimension", None)
        if callable(getter):
            try:
                value = getter()
                if value:
                    return int(value)
            except Exception:
                pass
        return self._dims

    def _load(self) -> None:
        if self._model is not None or self._encoder is not None:
            return
        if self._load_error is not None:
            if isinstance(self._load_error, EmbeddingUnavailableError):
                raise self._load_error
            raise EmbeddingUnavailableError(str(self._load_error)) from self._load_error
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            self._load_error = EmbeddingUnavailableError(
                "sentence-transformers não está instalado; embeddings reais "
                f"({self.model_name}) estão indisponíveis. Instale com: "
                "pip install sentence-transformers"
            )
            raise self._load_error from exc
        try:
            kwargs: dict[str, Any] = {}
            if self._device:
                kwargs["device"] = self._device
            self._model = SentenceTransformer(self.model_name, **kwargs)
            dims = self._infer_dims_from_model()
            if dims:
                self._dims = dims
            logger.info("Loaded embedding model: %s (%s dims)", self.model_name, self._dims)
        except Exception as exc:
            self._load_error = EmbeddingUnavailableError(
                f"Falha ao carregar o modelo de embeddings {self.model_name!r}: {exc}"
            )
            raise self._load_error from exc

    def _encode_raw(self, texts: list[str]) -> list[list[float]]:
        if self._encoder is not None:
            raw = self._encoder(texts)
        else:
            self._load()
            if self._model is None:
                raise EmbeddingUnavailableError(
                    f"Backend de embeddings indisponível para {self.model_name!r}."
                )
            raw = self._model.encode(
                texts,
                batch_size=self._batch_size,
                show_progress_bar=False,
                normalize_embeddings=False,
            )
        if hasattr(raw, "tolist"):
            raw = raw.tolist()
        vectors = [[float(v) for v in vec] for vec in raw]
        if len(vectors) != len(texts):
            raise EmbeddingUnavailableError(
                f"Encoder retornou {len(vectors)} vetores para {len(texts)} textos."
            )
        return vectors

    def embed(self, texts: list[str], *, kind: str = "passage") -> list[list[float]]:
        if not texts:
            return []
        if kind not in ("passage", "query"):
            raise ValueError("kind deve ser 'passage' ou 'query'")
        prefix = self.passage_prefix if kind == "passage" else self.query_prefix
        prepared = [f"{prefix}{text}" for text in texts]
        vectors = self._encode_raw(prepared)
        result: list[list[float]] = []
        for vector in vectors:
            if self._normalize:
                vector = _l2_normalize(vector)
            if self._dims is None:
                self._dims = len(vector)
            elif len(vector) != self._dims:
                raise EmbeddingUnavailableError(
                    f"Dimensão inconsistente: esperado {self._dims}, recebido {len(vector)}."
                )
            result.append(vector)
        return result

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self.embed(texts, kind="passage")

    def embed_query(self, text: str) -> list[float]:
        vectors = self.embed([text], kind="query")
        return vectors[0]
