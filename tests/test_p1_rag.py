"""Testes da Fase 1.3 — RAG real (embeddings, BM25, RRF, reranker, ACL, versionamento).

Cobre:
- Embeddings reais/injetáveis sem fallback MD5/hash;
- BM25 lexical, fusão RRF e degradação explícita;
- Reranker lexical e cross-encoder (injetado);
- ContextBuilder com citações e orçamento;
- Métricas e funções de avaliação;
- ACL fail-closed (dono/admin) no RAGService e no fluxo SQLite;
- Deduplicação por hash, versionamento e reindexação;
- Migração aditiva de schema.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import uuid

import pytest

from core.database.connection import reset_memory_connections
from core.exceptions import EmbeddingUnavailableError, RerankerUnavailableError
from core.knowledge.bm25 import BM25Index, tokenize
from core.knowledge.context import ContextBuilder
from core.knowledge.embedder import EmbeddingService
from core.knowledge.evaluation import (
    evaluate_retrieval,
    mrr,
    ndcg_at_k,
    recall_at_k,
)
from core.knowledge.metrics import RetrievalMetrics, RetrievalTimer
from core.knowledge.rag import RAGService
from core.knowledge.reranker import (
    CrossEncoderReranker,
    LexicalReranker,
    Reranker,
)
from core.knowledge.retrieval import HybridRetriever, reciprocal_rank_fusion
from core.knowledge.vector_store import InMemoryVectorStore

DIM_WORDS = [
    "python",
    "java",
    "banco",
    "dados",
    "seguranca",
    "criptografia",
    "receita",
    "marketing",
    "contrato",
    "sistemas",
    "relatorio",
]


def keyword_encoder(texts: list[str]) -> list[list[float]]:
    """Encoder determinístico para testes: presença de palavras-chave."""
    vectors: list[list[float]] = []
    for text in texts:
        lowered = str(text).lower()
        vec = [1.0 if word in lowered else 0.0 for word in DIM_WORDS]
        if not any(vec):
            # Vetor não nulo para textos genéricos.
            vec = [0.01] * len(DIM_WORDS)
        vectors.append(vec)
    return vectors


def make_embedder(model_name: str = "test-e5") -> EmbeddingService:
    return EmbeddingService(model_name=model_name, encoder=keyword_encoder)


@pytest.fixture
def db(monkeypatch):
    caminho = os.path.join(
        tempfile.gettempdir(), f"ryo_p1_rag_{uuid.uuid4().hex}.sqlite3"
    )
    monkeypatch.setenv("SQLITE_DB_PATH", caminho)
    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import database.sqlite.schema as legacy_schema

    legacy_schema._database_initialized_new = False

    from core.database.seed import ensure_seed

    ensure_seed()
    yield caminho
    reset_memory_connections()
    for suffix in ("", "-wal", "-shm"):
        path = caminho + suffix
        if os.path.exists(path):
            os.remove(path)


@pytest.fixture
def users(db):
    from memory import criar_usuario

    criar_usuario("admin_rag", "Senha@123")  # primeiro usuário => admin
    criar_usuario("alice", "Senha@123")
    criar_usuario("bob", "Senha@123")
    return {"admin": "admin_rag", "alice": "alice", "bob": "bob"}


class TestEmbeddings:
    def test_encoder_injetado_aplica_prefixos_e_normaliza(self):
        calls: list[list[str]] = []

        def encoder(texts):
            calls.append(list(texts))
            return [[3.0, 4.0] for _ in texts]

        svc = EmbeddingService(model_name="intfloat/multilingual-e5-small", encoder=encoder)
        assert svc.available is True
        vec = svc.embed_query("python")
        assert calls[-1] == ["query: python"]
        assert vec == [0.6, 0.8]
        docs = svc.embed_documents(["a", "b"])
        assert calls[-1] == ["passage: a", "passage: b"]
        assert len(docs) == 2
        assert svc.version == "intfloat/multilingual-e5-small:2"

    def test_sem_backend_levanta_erro_e_sem_fallback_hash(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        svc = EmbeddingService(model_name="intfloat/multilingual-e5-small")
        assert svc.available is False
        with pytest.raises(EmbeddingUnavailableError):
            svc.embed_query("teste")
        with pytest.raises(EmbeddingUnavailableError):
            svc.embed_documents(["a", "b"])
        # Segunda chamada continua falhando explicitamente.
        with pytest.raises(EmbeddingUnavailableError):
            svc.embed_query("outro")
        with pytest.raises(EmbeddingUnavailableError):
            _ = svc.dimensions

    def test_encoder_com_tamanho_invalido_falha(self):
        svc = EmbeddingService(model_name="test-e5", encoder=lambda texts: [[1.0]])
        with pytest.raises(EmbeddingUnavailableError, match="vetores"):
            svc.embed_documents(["a", "b"])

    def test_embed_vazio_e_kind_invalido(self):
        svc = make_embedder()
        assert svc.embed([]) == []
        assert svc.embed_documents([]) == []
        with pytest.raises(ValueError):
            svc.embed(["x"], kind="invalido")


class TestBM25:
    def test_ranking_lexical_com_acentos_e_stopwords(self):
        docs = [
            {"id": "a", "content": "Python é usado para dados e machine learning"},
            {"id": "b", "content": "Receitas de bolo de chocolate"},
            {"id": "c", "content": "Segurança e criptografia de dados"},
        ]
        index = BM25Index(docs)
        assert len(index) == 3
        result = index.search("dados", k=5)
        assert {r["id"] for r in result} == {"a", "c"}
        assert all("bm25_score" in r for r in result)

    def test_allowed_ids_e_min_score_e_limites(self):
        docs = [
            {"id": "a", "content": "contrato jurídico"},
            {"id": "b", "content": "contrato de marketing"},
        ]
        index = BM25Index(docs)
        assert {r["id"] for r in index.search("contrato", k=5, allowed_ids={"b"})} == {"b"}
        assert index.search("", k=5) == []
        assert index.search("contrato", k=0) == []
        assert index.search("inexistente", k=5) == []
        assert index.search("contrato", k=5, min_score=1e9) == []

    def test_tokenize_remove_acentos_e_stopwords(self):
        assert tokenize("O contrato de segurança") == ["contrato", "seguranca"]
        assert tokenize("a o e de") == ["a", "o", "e", "de"]


class TestRRF:
    def test_fusao_calcula_scores_e_preserva_fontes(self):
        lexical = [
            {"id": "a", "content": "A", "bm25_score": 3.0},
            {"id": "b", "content": "B", "bm25_score": 1.0},
        ]
        vector = [
            {"id": "b", "content": "B", "vector_score": 0.9},
            {"id": "c", "content": "C", "vector_score": 0.5},
        ]
        fused = reciprocal_rank_fusion(
            [lexical, vector], k=60, source_names=["bm25", "vector"]
        )
        by_id = {d["id"]: d for d in fused}
        assert set(by_id) == {"a", "b", "c"}
        assert by_id["a"]["rrf_score"] == pytest.approx(1 / 61)
        assert by_id["b"]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
        assert by_id["c"]["rrf_score"] == pytest.approx(1 / 62)
        assert fused[0]["id"] == "b"
        assert by_id["b"]["retrieval_sources"] == ["bm25", "vector"]
        assert by_id["a"]["retrieval_sources"] == ["bm25"]
        # Campos específicos de cada fonte são preservados.
        assert by_id["b"]["bm25_score"] == 1.0
        assert by_id["b"]["vector_score"] == 0.9

    def test_empate_resolvido_por_id_e_id_customizado(self):
        fused = reciprocal_rank_fusion(
            [[{"id": "z"}, {"id": "a"}]], k=60
        )
        assert [d["id"] for d in fused] == ["z", "a"]
        tied = reciprocal_rank_fusion(
            [[{"id": "b"}, {"id": "a"}]], k=60
        )
        assert [d["id"] for d in tied] == ["b", "a"]

        docs = [
            {"chunk_id": "x1", "content": "um"},
            {"chunk_id": "x2", "content": "dois"},
        ]
        custom = reciprocal_rank_fusion(
            [docs], k=10, id_resolver=lambda d: str(d["chunk_id"])
        )
        assert {d["id"] for d in custom} == {"x1", "x2"}
        assert custom[0]["rrf_score"] == pytest.approx(1 / 11)

    def test_rankings_vazios(self):
        assert reciprocal_rank_fusion([]) == []
        assert reciprocal_rank_fusion([[], []]) == []


class TestHybridRetriever:
    def test_modo_hibrido_usa_rrf_e_metricas(self):
        metrics = RetrievalMetrics()

        def lexical(query, limit):
            return [
                {"id": "a", "content": "python", "bm25_score": 2.0, "score": 0.9},
                {"id": "b", "content": "java", "bm25_score": 1.0, "score": 0.5},
            ]

        def vector(query, limit):
            return [
                {"id": "b", "content": "java", "vector_score": 0.95, "score": 0.95},
                {"id": "a", "content": "python", "vector_score": 0.2, "score": 0.2},
            ]

        retriever = HybridRetriever(
            lexical_search=lexical, vector_search=vector, metrics=metrics
        )
        results = retriever.search("python", k=2)
        by_id = {r["id"]: r for r in results}
        assert results[0]["id"] in ("a", "b")
        assert by_id["a"]["rrf_score"] == pytest.approx(1 / 61 + 1 / 62)
        assert by_id["b"]["rrf_score"] == pytest.approx(1 / 62 + 1 / 61)
        # Score público no modo híbrido reflete o RRF, não o score lexical.
        assert by_id["a"]["score"] == pytest.approx(by_id["a"]["rrf_score"])
        assert by_id["a"]["bm25_score"] == 2.0
        assert by_id["a"]["vector_score"] == 0.2
        snap = metrics.snapshot()
        assert snap["queries"] == 1
        assert snap["hybrid_queries"] == 1
        assert snap["lexical_queries"] == 1
        assert snap["vector_queries"] == 1
        assert snap["modes"]["hybrid"] == 1
        assert snap["results_returned"] == 2

    def test_degradacao_lexical_explicita_sem_embeddings(self):
        metrics = RetrievalMetrics()

        def lexical(query, limit):
            return [{"id": "a", "content": "python dados", "bm25_score": 2.5}]

        def vector(query, limit):
            raise EmbeddingUnavailableError("sem modelo")

        retriever = HybridRetriever(
            lexical_search=lexical, vector_search=vector, metrics=metrics
        )
        results = retriever.search("python", k=5)
        assert len(results) == 1
        assert results[0]["id"] == "a"
        assert results[0]["score"] == 2.5
        assert results[0]["reranker"] == "none"
        snap = metrics.snapshot()
        assert snap["embedding_unavailable"] == 1
        assert snap["modes"]["lexical_only"] == 1
        assert snap["lexical_only_queries"] == 1

    def test_erro_generico_no_vetor_degrada_e_contabiliza(self):
        metrics = RetrievalMetrics()
        retriever = HybridRetriever(
            lexical_search=lambda q, limit: [{"id": "a", "content": "x"}],
            vector_search=lambda q, limit: (_ for _ in ()).throw(RuntimeError("boom")),
            metrics=metrics,
        )
        results = retriever.search("x")
        assert [r["id"] for r in results] == ["a"]
        snap = metrics.snapshot()
        assert snap["vector_errors"] == 1
        assert snap["embedding_unavailable"] == 0
        assert snap["modes"]["lexical_only"] == 1

    def test_access_filter_aplicado_em_ambas_fontes(self):
        def lexical(query, limit):
            return [{"id": "a"}, {"id": "secreto"}]

        def vector(query, limit):
            return [{"id": "a"}, {"id": "secreto"}]

        retriever = HybridRetriever(
            lexical_search=lexical, vector_search=vector
        )
        results = retriever.search("x", access_filter=lambda d: d["id"] != "secreto")
        assert [r["id"] for r in results] == ["a"]

    def test_reranker_customizado_e_backend_metricas(self):
        metrics = RetrievalMetrics()

        class FakeReranker:
            enabled = True

            def rerank(self, query, results, top_k=None):
                # Inverte a ordem do RRF (b, a) para provar que o reranker age.
                ordered = sorted(results, key=lambda r: r["id"])
                for item in ordered:
                    item["reranker"] = "cross-encoder"
                    item["score"] = 0.77
                return ordered[:top_k]

        retriever = HybridRetriever(
            lexical_search=lambda q, limit: [{"id": "a"}, {"id": "b"}],
            vector_search=lambda q, limit: [{"id": "b"}],
            reranker=FakeReranker(),
            metrics=metrics,
        )
        results = retriever.search("x", k=1)
        assert [r["id"] for r in results] == ["a"]
        assert results[0]["reranker"] == "cross-encoder"
        assert results[0]["score"] == 0.77
        snap = metrics.snapshot()
        assert snap["rerank_calls"] == 1
        assert snap["rerank_cross_encoder"] == 1

    def test_sem_resultados_registra_metrica(self):
        metrics = RetrievalMetrics()
        retriever = HybridRetriever(
            lexical_search=lambda q, limit: [],
            vector_search=lambda q, limit: [],
            metrics=metrics,
        )
        assert retriever.search("nada") == []
        snap = metrics.snapshot()
        assert snap["queries"] == 1
        assert snap["results_returned"] == 0
        assert snap["modes"]["hybrid"] == 1

    def test_modo_apenas_vetorial(self):
        metrics = RetrievalMetrics()
        retriever = HybridRetriever(
            lexical_search=lambda q, limit: [],
            vector_search=lambda q, limit: [{"id": "v", "vector_score": 0.8}],
            metrics=metrics,
        )
        results = retriever.search("x")
        assert [r["id"] for r in results] == ["v"]
        assert results[0]["score"] == pytest.approx(1 / 61)
        assert metrics.snapshot()["modes"]["vector_only"] == 1


class TestRerankers:
    def test_lexical_reranker_reordena_por_cobertura(self):
        results = [
            {"id": "1", "content": "java programacao", "score": 0.9},
            {"id": "2", "content": "python programacao dados", "score": 0.2},
        ]
        ranked = LexicalReranker().rerank("python dados", results, top_k=2)
        assert ranked[0]["id"] == "2"
        assert ranked[0]["reranker"] == "lexical"
        assert "rerank_score" in ranked[0]
        assert LexicalReranker().rerank("x", []) == []

    def test_cross_encoder_com_scorer_injetado_e_erro_de_contagem(self):
        ce = CrossEncoderReranker(scorer=lambda query, docs: [0.1, 0.9])
        results = [
            {"id": "a", "content": "primeiro"},
            {"id": "b", "content": "segundo"},
        ]
        ranked = ce.rerank("q", results, top_k=1)
        assert ranked[0]["id"] == "b"
        assert ranked[0]["reranker"] == "cross-encoder"
        assert ranked[0]["score"] == pytest.approx(0.9)

        bad = CrossEncoderReranker(scorer=lambda query, docs: [0.5])
        with pytest.raises(RerankerUnavailableError):
            bad.rerank("q", results)
        assert ce.rerank("q", []) == []

    def test_cross_encoder_sem_backend_falha_e_fachada_degrada(self, monkeypatch):
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        ce = CrossEncoderReranker(model_name="inexistente")
        results = [{"id": "a", "content": "python dados", "score": 0.1}]
        with pytest.raises(RerankerUnavailableError):
            ce.rerank("python", results)

        facade = Reranker(enabled=True, cross_encoder=ce)
        ranked = facade.rerank("python", results)
        assert ranked[0]["reranker"] == "lexical"

        strict = Reranker(enabled=True, cross_encoder=ce, require_cross_encoder=True)
        with pytest.raises(RerankerUnavailableError):
            strict.rerank("python", results)

    def test_reranker_desabilitado_mantem_ordem(self):
        facade = Reranker(enabled=False)
        results = [{"id": "a", "content": "x"}, {"id": "b", "content": "y"}]
        ranked = facade.rerank("x", results)
        assert [r["id"] for r in ranked] == ["a", "b"]
        assert all(r["reranker"] == "disabled" for r in ranked)
        assert facade.rerank("x", []) == []


class TestContextBuilder:
    def test_citacoes_formatos(self):
        assert ContextBuilder.citation_for(
            {"metadata": {"filename": "doc.pdf", "chunk_index": 3}}
        ) == "doc.pdf#3"
        assert ContextBuilder.citation_for(
            {"metadata": {"original_name": "a.txt", "chunk_index": 0}}
        ) == "a.txt#0"
        assert ContextBuilder.citation_for(
            {"metadata": {"doc_id": "abc"}}
        ) == "abc"
        assert ContextBuilder.citation_for(
            {"metadata": {"filename": "a.txt", "doc_id": "abc"}}
        ) == "a.txt#doc:abc"
        assert ContextBuilder.citation_for({"metadata": {}}) == "desconhecido"

    def test_build_inclui_citas_e_separador(self):
        results = [
            {"content": "Primeiro trecho", "metadata": {"filename": "a.txt", "chunk_index": 0}},
            {"content": "Segundo trecho", "metadata": {"filename": "a.txt", "chunk_index": 1}},
        ]
        builder = ContextBuilder()
        context = builder.build(results)
        assert "[Fonte: a.txt#0]" in context
        assert "[Fonte: a.txt#1]" in context
        assert "---" in context
        assert builder.build([]) == ""

    def test_orcamento_max_chars_e_max_tokens(self):
        results = [
            {"content": "x" * 500, "metadata": {"filename": "a.txt", "chunk_index": 0}},
            {"content": "y" * 500, "metadata": {"filename": "a.txt", "chunk_index": 1}},
        ]
        builder = ContextBuilder(max_chars=200)
        ctx = builder.build(results)
        assert len(ctx) <= 200
        assert ctx.startswith("[Fonte: a.txt#0]")

        ctx_tokens = builder.build(results, max_tokens=10)  # ~40 chars
        assert len(ctx_tokens) <= 40

        tiny = builder.build(results, max_chars=5)
        assert len(tiny) <= 5
        assert tiny == "[Font"

        ctx_chunks = ContextBuilder(max_chunks=1).build(results)
        assert "a.txt#0" in ctx_chunks
        assert "a.txt#1" not in ctx_chunks


class TestMetricsAndEvaluation:
    def test_retrieval_metrics_snapshot(self):
        metrics = RetrievalMetrics()
        metrics.record_lexical()
        metrics.record_query(
            mode="hybrid", latency_ms=10.0, results=2,
            vector_available=True,
        )
        metrics.record_query(
            mode="lexical_only", latency_ms=30.0, results=0,
            vector_available=False, embedding_unavailable=True,
        )
        metrics.record_rerank("lexical")
        metrics.record_rerank("cross-encoder")
        metrics.record_ingestion(duplicate=True)
        metrics.record_ingestion(duplicate=False, chunks=3, embedded=2)
        metrics.record_reindex(4)
        snap = metrics.snapshot()
        assert snap["queries"] == 2
        assert snap["hybrid_queries"] == 1
        assert snap["lexical_only_queries"] == 1
        assert snap["embedding_unavailable"] == 1
        assert snap["vector_queries"] == 1
        assert snap["rerank_lexical"] == 1
        assert snap["rerank_cross_encoder"] == 1
        assert snap["results_returned"] == 2
        assert snap["avg_results"] == 1.0
        assert snap["avg_latency_ms"] == 20.0
        assert snap["modes"] == {"hybrid": 1, "lexical_only": 1}
        assert snap["ingestions"] == 2
        assert snap["duplicate_ingestions"] == 1
        assert snap["embedded_chunks"] == 2
        assert snap["reindex_runs"] == 1
        assert snap["reindexed_chunks"] == 4

    def test_evaluation_metricas(self):
        assert recall_at_k({"a", "b"}, ["a", "c"], 2) == 0.5
        assert recall_at_k(set(), ["a"], 2) == 0.0
        assert mrr({"b"}, ["a", "b", "c"]) == pytest.approx(0.5)
        assert mrr({"x"}, ["a"]) == 0.0
        assert mrr(set(), []) == 0.0
        # DCG = 1/log2(2) + 1/log2(3), IDCG = 1/log2(2) + 1/log2(3)
        assert ndcg_at_k({"a", "b"}, ["a", "b"], 2) == pytest.approx(1.0)
        assert ndcg_at_k({"a"}, ["b", "a"], 1) == pytest.approx(0.0)
        assert ndcg_at_k({"a", "b", "c"}, ["a"], 5) == pytest.approx(
            1.0 / (1.0 + 1 / 1.584962500721156 + 1 / 2.0)
        )
        assert ndcg_at_k(set(), ["a"], 2) == 0.0
        report = evaluate_retrieval([
            {"relevant": {"a"}, "retrieved": ["a", "b"]},
            {"relevant": {"b"}, "retrieved": ["a", "b"]},
        ], k=2)
        assert report == {"recall@k": 1.0, "mrr": 0.75, "ndcg@k": 0.815465}
        assert evaluate_retrieval([]) == {"recall@k": 0.0, "mrr": 0.0, "ndcg@k": 0.0}

    def test_retrieval_timer(self):
        with RetrievalTimer() as timer:
            pass
        assert timer.elapsed_ms >= 0.0


class TestRAGService:
    def _service(self, embedder=None) -> RAGService:
        embedder = embedder or make_embedder()
        store = InMemoryVectorStore(embedder=embedder)
        return RAGService(
            vector_store=store,
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
        )

    def test_index_busca_hibrida_e_versionamento(self, users):
        service = self._service()
        assert service._owner_allowed({"username": "alice"}, None) is False
        assert service._owner_allowed({"username": "alice"}, "alice") is True
        assert service._owner_allowed({"username": "alice"}, "bob") is False

        count = service.index(
            "doc-alice",
            "Python para dados e seguranca.",
            {"username": "alice", "filename": "alice.txt", "department": "Tecnologia"},
        )
        assert count == 1
        chunk_id = "doc-alice_chunk_0"
        meta = service._chunks[chunk_id]["metadata"]
        assert meta["embedding_version"] == service.embedder.version
        assert meta["content_hash"]
        assert meta["doc_id"] == "doc-alice"

        results = service.search(
            "python dados", n_results=5, username="alice"
        )
        assert results
        assert results[0]["id"] == chunk_id
        assert results[0]["retrieval_sources"] == ["bm25", "vector"]
        assert results[0]["rrf_score"] > 0

        # Reindexação do mesmo doc substitui chunks (idempotente).
        assert service.index("doc-alice", "Outro conteudo sobre contratos.", {
            "username": "alice", "filename": "alice.txt"
        }) == 1
        assert "doc-alice_chunk_0" in service._chunks
        results2 = service.search("contratos", username="alice")
        assert results2 and "contratos" in results2[0]["content"]

        stats = service.stats()
        assert stats["documents"] == 1
        assert stats["chunks"] == 1
        assert stats["embedding_available"] is True
        assert stats["vector_store_count"] == 1
        assert stats["metrics"]["ingestions"] == 2
        assert stats["metrics"]["embedded_chunks"] == 2

    def test_acl_fail_closed_isolamento_entre_usuarios_e_admin(self, users):
        service = self._service()
        service.index(
            "doc-alice",
            "Python criptografia seguranca sistemas",
            {"username": "alice", "filename": "alice.txt", "department": "Geral"},
        )
        service.index(
            "doc-bob",
            "Receita marketing sistemas",
            {"username": "bob", "filename": "bob.txt", "department": "Marketing"},
        )

        # Sem identidade: nada é retornado.
        assert service.search("sistemas") == []
        assert service.search_with_context("sistemas") == ""

        # Usuário comum vê apenas os próprios documentos.
        alice_results = service.search("sistemas", username="alice")
        assert [r["id"] for r in alice_results] == ["doc-alice_chunk_0"]
        bob_results = service.search("sistemas", username="bob")
        assert [r["id"] for r in bob_results] == ["doc-bob_chunk_0"]

        # Admin vê todos.
        admin_ids = {r["id"] for r in service.search("sistemas", username=users["admin"])}
        assert admin_ids == {"doc-alice_chunk_0", "doc-bob_chunk_0"}

        # Filtro por departamento aplicado para admin.
        dept_ids = {
            r["id"]
            for r in service.search(
                "sistemas", username=users["admin"], department="Marketing"
            )
        }
        assert dept_ids == {"doc-bob_chunk_0"}

        # Contexto citável inclui fonte e chunk.
        ctx = service.search_with_context(
            "sistemas", username="alice", max_chars=500
        )
        assert "[Fonte: alice.txt#0]" in ctx
        assert "bob.txt" not in ctx

    def test_busca_lexical_quando_embeddings_indisponiveis(self, monkeypatch, users):
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        embedder = EmbeddingService(model_name="sem-modelo")
        store = InMemoryVectorStore(embedder=embedder)
        service = RAGService(
            vector_store=store,
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
        )
        count = service.index(
            "d1", "Python para análise de dados.", {"username": "alice"}
        )
        assert count >= 1
        assert service.last_embedding_error
        meta = service._chunks["d1_chunk_0"]["metadata"]
        assert "embedding_version" not in meta
        assert service.metrics.snapshot()["embedded_chunks"] == 0

        # InMemoryVectorStore.search tenta embed_query -> EmbeddingUnavailableError;
        # retriever degrada para BM25 explicitamente.
        results = service.search("python dados", username="alice")
        assert results and "Python" in results[0]["content"]
        snap = service.metrics.snapshot()
        assert snap["modes"]["lexical_only"] == 1
        assert service.stats()["embedding_available"] is False
        assert service.last_embedding_error

    def test_reindex_atualiza_versao_e_degrada_sem_embeddings(self, users, monkeypatch):
        embedder = make_embedder("modelo-v1")
        store = InMemoryVectorStore(embedder=embedder)
        service = RAGService(
            vector_store=store,
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
        )
        service.index("d1", "Python dados seguranca", {"username": "alice"})
        old_version = service._chunks["d1_chunk_0"]["metadata"]["embedding_version"]
        assert old_version.startswith("modelo-v1")

        # Simula nova versão do modelo e reindexa.
        embedder.model_name = "modelo-v2"
        reindexed = service.reindex("d1")
        assert reindexed == 1
        new_version = service._chunks["d1_chunk_0"]["metadata"]["embedding_version"]
        assert new_version.startswith("modelo-v2")
        assert new_version != old_version
        stored = store._items["d1_chunk_0"]
        assert stored["metadata"]["embedding_version"] == new_version
        assert service.metrics.snapshot()["reindexed_chunks"] == 1

        # Falha de embeddings no reindex não levanta exceção nem altera metadados.
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        failing = EmbeddingService(model_name="quebrado")
        original = service._embedder
        service._embedder = failing
        try:
            assert service.reindex("d1") == 0
            assert "modelo-v2" in service._chunks["d1_chunk_0"]["metadata"]["embedding_version"]
            assert service.last_embedding_error
        finally:
            service._embedder = original
        assert service.reindex("inexistente") == 0

    def test_reindex_com_store_falhando_nao_marca_versao(self, users):
        embedder = make_embedder("v1")
        store = InMemoryVectorStore(embedder=embedder)
        service = RAGService(
            vector_store=store,
            embedder=embedder,
            reranker=Reranker(enabled=False),
        )
        service.index("d1", "texto simples", {"username": "alice"})
        version = service._chunks["d1_chunk_0"]["metadata"]["embedding_version"]

        class BrokenStore:
            def __init__(self, inner):
                self.inner = inner
                self.count = inner.count

            def add(self, *args, **kwargs):
                raise RuntimeError("store fora do ar")

            def delete(self, *args, **kwargs):
                return None

        service._store = BrokenStore(store)
        embedder.model_name = "v2"
        assert service.reindex("d1") == 0
        assert service._chunks["d1_chunk_0"]["metadata"]["embedding_version"] == version
        assert "store fora do ar" in service.last_embedding_error

    def test_dedup_de_chunks_identicos_no_mesmo_documento(self, users):
        from core.knowledge.chunker import chunk_by_paragraphs

        service = self._service()
        paragraph = " ".join(f"palavra{i}" for i in range(260))
        text = paragraph + "\n\n" + paragraph
        all_chunks = chunk_by_paragraphs(text)
        unique_contents = {c["content"] for c in all_chunks}
        assert len(all_chunks) > len(unique_contents)
        count = service.index("dup", text, {"username": "alice"})
        assert count == len(unique_contents)
        assert count == len(service._chunks)
        hashes = [
            c["metadata"]["content_hash"] for c in service._chunks.values()
        ]
        assert len(hashes) == len(set(hashes))


class TestSQLiteRAG:
    def _processor(self, embedder=None, metrics=None):
        from modules.rag.processor import DocumentProcessor

        return DocumentProcessor(
            embedder=embedder or make_embedder(),
            metrics=metrics or RetrievalMetrics(),
        )

    def test_ingestao_dedup_embedding_version_e_reindex(self, db, users, tmp_path):
        metrics = RetrievalMetrics()
        embedder = make_embedder("sqlite-v1")
        processor = self._processor(embedder, metrics)
        from modules.rag.processor import DocumentProcessor

        f1 = tmp_path / "alice.txt"
        f1.write_text("Python para análise de dados e segurança.", encoding="utf-8")
        doc_id = processor.process_and_store(
            str(f1), "alice", "alice.txt", "alice.txt", ".txt", f1.stat().st_size
        )
        doc = processor.get_document(doc_id)
        assert doc is not None
        assert doc["content_hash"]
        assert doc["embedding_version"] == embedder.version
        rows = processor.list_documents(username="alice")
        assert [r["id"] for r in rows] == [doc_id]
        assert doc["department"]  # preenchido pelo papel do usuário
        assert processor.stats()["total_vectors"] >= 1
        snap = metrics.snapshot()
        assert snap["ingestions"] == 1
        assert snap["embedded_chunks"] >= 1

        # Dedup por usuário + hash de conteúdo normalizado.
        other_path = tmp_path / "copia.txt"
        other_path.write_text(
            "Python para análise de dados e segurança.", encoding="utf-8"
        )
        same_id = processor.process_and_store(
            str(other_path), "alice", "copia.txt", "copia.txt", ".txt",
            other_path.stat().st_size,
        )
        assert same_id == doc_id
        assert metrics.snapshot()["duplicate_ingestions"] == 1

        # Outro usuário com o mesmo conteúdo recebe documento próprio.
        bob_id = processor.process_and_store(
            str(other_path), "bob", "copia.txt", "copia.txt", ".txt",
            other_path.stat().st_size,
        )
        assert bob_id != doc_id
        assert processor.get_document(bob_id)["username"] == "bob"

        # Reindexação explícita atualiza versão em documents e chunk_embeddings.
        embedder.model_name = "sqlite-v2"
        reindexed = processor.reindex_document(doc_id)
        assert reindexed >= 1
        assert processor.get_document(doc_id)["embedding_version"].startswith("sqlite-v2")
        from core.database.connection import get_connection, release_connection

        conn = get_connection()
        try:
            versions = {
                r["embedding_version"]
                for r in conn.execute(
                    "SELECT ce.embedding_version FROM chunk_embeddings ce "
                    "JOIN document_chunks dc ON dc.id = ce.chunk_id "
                    "WHERE dc.document_id = ?",
                    (doc_id,),
                ).fetchall()
            }
        finally:
            release_connection(conn)
        assert versions == {embedder.version}

        # reindex_all de não-admin afeta apenas os próprios documentos.
        embedder.model_name = "sqlite-v3"
        result = processor.reindex_all(username="alice")
        assert result["documents"] == 1
        assert result["errors"] == []
        assert processor.get_document(doc_id)["embedding_version"].startswith("sqlite-v3")
        assert processor.get_document(bob_id)["embedding_version"].startswith("sqlite-v1")

        # Admin reindexa todos.
        result_admin = processor.reindex_all(username=users["admin"])
        assert result_admin["documents"] == 2
        assert processor.get_document(bob_id)["embedding_version"].startswith("sqlite-v3")

    def test_reindex_falha_explicita_sem_embeddings(self, db, users, tmp_path, monkeypatch):
        embedder = make_embedder("sqlite-v1")
        processor = self._processor(embedder, RetrievalMetrics())
        f1 = tmp_path / "doc.txt"
        f1.write_text("Conteúdo técnico sobre contratos.", encoding="utf-8")
        doc_id = processor.process_and_store(
            str(f1), "alice", "doc.txt", "doc.txt", ".txt", f1.stat().st_size
        )
        original_version = processor.get_document(doc_id)["embedding_version"]

        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        failing = self._processor(EmbeddingService(model_name="indisponivel"), RetrievalMetrics())
        from core.exceptions import EmbeddingUnavailableError as Err

        with pytest.raises(Err):
            failing.reindex_document(doc_id)
        assert failing.get_document(doc_id)["embedding_version"] == original_version
        report = failing.reindex_all()
        assert report["documents"] == 0
        assert report["errors"]
        assert str(report["errors"][0]["document_id"]) == doc_id

    def test_semantic_search_hibrida_com_acl_e_contexto(self, db, users, tmp_path):
        from modules.rag.search import SemanticSearch

        embedder = make_embedder("search-v1")
        processor = self._processor(embedder, RetrievalMetrics())
        f1 = tmp_path / "alice.txt"
        f1.write_text("Python criptografia segurança sistemas", encoding="utf-8")
        f2 = tmp_path / "bob.txt"
        f2.write_text("Receita marketing sistemas", encoding="utf-8")
        alice_doc = processor.process_and_store(
            str(f1), "alice", "alice.txt", "alice.txt", ".txt", f1.stat().st_size
        )
        bob_doc = processor.process_and_store(
            str(f2), "bob", "bob.txt", "bob.txt", ".txt", f2.stat().st_size
        )

        searcher = SemanticSearch(
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
            max_context_chars=1000,
        )

        assert searcher.search("sistemas") == []
        assert searcher.search("sistemas", username=None) == []

        alice_results = searcher.search("sistemas", username="alice", n_results=5)
        assert alice_results
        assert all(r["metadata"]["username"] == "alice" for r in alice_results)
        assert any(r["metadata"]["document_id"] == alice_doc for r in alice_results)

        bob_results = searcher.search("sistemas", username="bob", n_results=5)
        assert bob_results
        assert all(r["metadata"]["username"] == "bob" for r in bob_results)

        admin_results = searcher.search("sistemas", username=users["admin"], n_results=10)
        doc_ids = {r["metadata"]["document_id"] for r in admin_results}
        assert {alice_doc, bob_doc}.issubset(doc_ids)

        ctx = searcher.search_with_context("criptografia", username="alice", n_results=3)
        assert "[Fonte: alice.txt#" in ctx
        assert "bob.txt" not in ctx
        # Orçamento de contexto respeitado.
        small = SemanticSearch(
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
            max_context_chars=10,
        )
        bounded = small.search_with_context("sistemas", username="alice")
        assert len(bounded) <= 10

        snap = searcher.metrics.snapshot()
        assert snap["queries"] >= 4
        assert snap["modes"].get("hybrid", 0) >= 1
        stats = searcher.stats()
        assert stats["embedding_version"].startswith("search-v1")
        assert stats["reranker"] == "disabled"
        assert "metrics" in stats

    def test_semantic_search_degrada_para_lexical_sem_embeddings(
        self, db, users, tmp_path, monkeypatch
    ):
        from modules.rag.search import SemanticSearch

        good = make_embedder("search-v1")
        processor = self._processor(good, RetrievalMetrics())
        f1 = tmp_path / "doc.txt"
        f1.write_text("Manual de segurança e criptografia.", encoding="utf-8")
        processor.process_and_store(
            str(f1), "alice", "doc.txt", "doc.txt", ".txt", f1.stat().st_size
        )

        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        bad = EmbeddingService(model_name="indisponivel")
        searcher = SemanticSearch(
            embedder=bad,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
        )
        results = searcher.search("criptografia", username="alice")
        assert results
        assert "criptografia" in results[0]["content"].lower()
        snap = searcher.metrics.snapshot()
        assert snap["embedding_unavailable"] >= 1
        assert snap["modes"].get("lexical_only", 0) == 1

    def test_fallback_search_lexical_legado_respeita_acl(self, db, users, tmp_path):
        from modules.rag.search import SemanticSearch

        embedder = make_embedder()
        processor = self._processor(embedder, RetrievalMetrics())
        f1 = tmp_path / "a.txt"
        f1.write_text("Python dados", encoding="utf-8")
        f2 = tmp_path / "b.txt"
        f2.write_text("Python receitas", encoding="utf-8")
        processor.process_and_store(
            str(f1), "alice", "a.txt", "a.txt", ".txt", f1.stat().st_size
        )
        processor.process_and_store(
            str(f2), "bob", "b.txt", "b.txt", ".txt", f2.stat().st_size
        )
        searcher = SemanticSearch(
            embedder=embedder,
            reranker=Reranker(enabled=False),
            metrics=RetrievalMetrics(),
        )
        assert searcher._fallback_search("python") == []
        rows = searcher._fallback_search("python", username="alice")
        assert rows and all(r["metadata"]["username"] == "alice" for r in rows)


class TestSchemaMigration:
    def test_migracao_aditiva_adiciona_colunas_e_tabela(self, monkeypatch, tmp_path):
        import sqlite3

        caminho = str(tmp_path / "antigo.sqlite3")
        conn = sqlite3.connect(caminho)
        conn.execute(
            """
            CREATE TABLE documents (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL,
                original_name TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_size INTEGER DEFAULT 0,
                username TEXT NOT NULL,
                department TEXT DEFAULT '',
                uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
                processed INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            "INSERT INTO documents (id, filename, original_name, file_type, username) "
            "VALUES ('old', 'f', 'f.txt', '.txt', 'u')"
        )
        conn.commit()
        conn.close()

        monkeypatch.setenv("SQLITE_DB_PATH", caminho)
        reset_memory_connections()
        from core.database.schema import criar_tabelas

        criar_tabelas()

        conn = sqlite3.connect(caminho)
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            assert {"content_hash", "embedding_version"}.issubset(columns)
            row = conn.execute(
                "SELECT content_hash, embedding_version FROM documents WHERE id='old'"
            ).fetchone()
            assert row == ("", "")
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            assert "chunk_embeddings" in tables
            # Idempotente ao rodar novamente.
            criar_tabelas()
        finally:
            conn.close()
        reset_memory_connections()
