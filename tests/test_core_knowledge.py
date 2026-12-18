import os
import sys
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _db_env():
    db_path = os.path.join(tempfile.gettempdir(), "ryo_test_knowledge.sqlite3")
    os.environ["SQLITE_DB_PATH"] = db_path
    os.environ["AI_PROVIDER"] = "groq"
    os.environ["API_GROQ"] = "test-key-123"
    yield
    if os.path.exists(db_path):
        os.remove(db_path)


@pytest.fixture(scope="session")
def _core():
    from core import init_core
    return init_core(reload_config=True)


class TestChunker:
    def test_chunk_by_paragraphs_empty(self):
        from core.knowledge.chunker import chunk_by_paragraphs
        assert chunk_by_paragraphs("") == []

    def test_chunk_by_paragraphs_single(self):
        from core.knowledge.chunker import chunk_by_paragraphs
        chunks = chunk_by_paragraphs("Hello world", max_chars=100)
        assert len(chunks) == 1
        assert chunks[0]["content"] == "Hello world"

    def test_chunk_by_paragraphs_multi(self):
        from core.knowledge.chunker import chunk_by_paragraphs
        text = "Para um. " * 50 + "\n\n" + "Para dois. " * 50
        chunks = chunk_by_paragraphs(text, max_chars=200)
        assert len(chunks) >= 2

    def test_chunk_by_sentences_empty(self):
        from core.knowledge.chunker import chunk_by_sentences
        assert chunk_by_sentences("") == []

    def test_chunk_by_sentences_single(self):
        from core.knowledge.chunker import chunk_by_sentences
        chunks = chunk_by_sentences("Hello. World. Test.", max_sentences=5)
        assert len(chunks) == 1

    def test_chunk_by_sentences_multi(self):
        from core.knowledge.chunker import chunk_by_sentences
        text = ". ".join(["Sentence " + str(i) for i in range(20)])
        chunks = chunk_by_sentences(text, max_sentences=3, overlap_sentences=0)
        assert len(chunks) >= 6

    def test_chunk_indexes(self):
        from core.knowledge.chunker import chunk_by_paragraphs
        text = "Para um.\n\nPara dois.\n\nPara tres."
        chunks = chunk_by_paragraphs(text, max_chars=500)
        for i, c in enumerate(chunks):
            assert c["index"] == i


class TestEmbedder:
    def test_query_and_passage_prefixes_and_normalization(self):
        from core.knowledge.embedder import EmbeddingService

        calls: list[list[str]] = []

        def fake_encoder(texts: list[str]) -> list[list[float]]:
            calls.append(list(texts))
            return [[3.0, 4.0] if "foo" in t else [0.0, 5.0] for t in texts]

        embedder = EmbeddingService(
            model_name="intfloat/multilingual-e5-small",
            encoder=fake_encoder,
        )
        vec = embedder.embed_query("foo")
        assert calls[-1] == ["query: foo"]
        assert vec == [0.6, 0.8]
        assert embedder.dimensions == 2
        assert embedder.version == "intfloat/multilingual-e5-small:2"

        result = embedder.embed_documents(["bar", "foo"])
        assert calls[-1] == ["passage: bar", "passage: foo"]
        assert result == [[0.0, 1.0], [0.6, 0.8]]

    def test_missing_backend_raises_instead_of_hash_fallback(self, monkeypatch):
        import sys

        from core.exceptions import EmbeddingUnavailableError
        from core.knowledge.embedder import EmbeddingService

        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        embedder = EmbeddingService(model_name="intfloat/multilingual-e5-small")
        with pytest.raises(EmbeddingUnavailableError):
            embedder.embed_query("teste")
        assert embedder.available is False


class TestRAGService:
    def test_rerank(self):
        from core.knowledge.rag import RAGService

        results = [
            {"content": "python is a programming language", "metadata": {}, "score": 0.5},
            {"content": "java is also a language", "metadata": {}, "score": 0.8},
        ]
        reranked = RAGService._rerank("python programming", results)
        assert len(reranked) == 2
        assert reranked[0]["score"] >= reranked[1]["score"]

    def test_search_with_context_empty(self):
        from core.knowledge.rag import RAGService
        svc = RAGService()
        ctx = svc.search_with_context("test", n_results=5)
        assert ctx == ""


class TestConversationMemory:
    def _init(self):
        from core import init_core
        c = init_core(reload_config=True)
        repo = c.resolve("user_repository")
        repo.create("testuser", "hash")
        repo2 = c.resolve("session_repository")
        repo2.create("sess-test", "testuser", "tok", "2099-12-31")
        return c

    def test_add_and_get(self):
        c = self._init()
        mem = c.resolve("conversation_memory")
        mem.add_message("sess-test", "Hello", "human")
        mem.add_message("sess-test", "Hi there", "ai")
        history = mem.get_history("sess-test")
        assert len(history) == 2
        assert history[0].role == "human"
        assert history[1].content == "Hi there"

    def test_get_history_for_prompt(self):
        c = self._init()
        mem = c.resolve("conversation_memory")
        mem.add_message("sess-test", "Hello", "human")
        prompt = mem.get_history_for_prompt("sess-test")
        assert "human: Hello" in prompt

    def test_clear(self):
        c = self._init()
        mem = c.resolve("conversation_memory")
        mem.add_message("sess-test", "Hello", "human")
        assert len(mem.get_history("sess-test")) == 1
        mem.clear("sess-test")
        assert len(mem.get_history("sess-test")) == 0


class TestLongTermMemory:
    def _init(self):
        from core import init_core
        c = init_core(reload_config=True)
        repo = c.resolve("user_repository")
        repo.create("testuser", "hash")
        return c

    def test_store_and_get(self):
        c = self._init()
        mem = c.resolve("long_term_memory")
        mem.store_fact("testuser", "Python is used for AI", source="chat")
        facts = mem.get_facts("testuser")
        assert len(facts) >= 1
        assert "Python" in facts[0]["fact"]

    def test_parse_facts(self):
        from core.memory.long_term import LongTermMemory
        result = LongTermMemory._parse_facts('["fact one", "fact two"]')
        assert result == ["fact one", "fact two"]

    def test_parse_facts_invalid(self):
        from core.memory.long_term import LongTermMemory
        result = LongTermMemory._parse_facts("not json")
        assert result == []


class TestWorkflowDefinition:
    def test_workflow_creation(self):
        from core.workflow.definition import Workflow, WorkflowStep, StepType

        wf = Workflow(name="test", username="user")
        step = wf.add_step(WorkflowStep(
            name="echo_test", step_type=StepType.TOOL,
            tool_name="echo", args={"msg": "hello"},
        ))
        assert wf.get_step(step.id) is not None
        assert len(wf.steps) == 1

    def test_get_ready_steps(self):
        from core.workflow.definition import Workflow, WorkflowStep, StepType, WorkflowStatus

        wf = Workflow(name="test")
        s1 = wf.add_step(WorkflowStep(name="step1", step_type=StepType.TOOL))
        s2 = wf.add_step(WorkflowStep(name="step2", step_type=StepType.TOOL, depends_on=[s1.id]))
        s1.status = WorkflowStatus.COMPLETED
        ready = wf.get_ready_steps()
        assert s2 in ready

    def test_is_complete(self):
        from core.workflow.definition import Workflow, WorkflowStep, StepType, WorkflowStatus

        wf = Workflow(name="test")
        s1 = wf.add_step(WorkflowStep(name="s1", step_type=StepType.TOOL))
        s1.status = WorkflowStatus.COMPLETED
        assert wf.is_complete()

    def test_step_types(self):
        from core.workflow.definition import StepType
        assert StepType.TOOL.value == "tool"
        assert StepType.AGENT.value == "agent"


class TestWorkflowExecutor:
    def test_execute_with_no_tools(self):
        from core.workflow.definition import Workflow
        from core.workflow.executor import WorkflowExecutor

        executor = WorkflowExecutor()
        wf = Workflow(name="empty", username="test")
        result = executor.execute(wf)
        assert result.status.name == "COMPLETED"

    def test_resolve_args(self):
        from core.workflow.executor import WorkflowExecutor
        from core.agent.tool import ToolContext

        executor = WorkflowExecutor()
        resolved = executor._resolve_args(
            {"msg": "Hello {{username}}", "count": 3},
            ToolContext(username="julio"),
        )
        assert resolved["msg"] == "Hello julio"
        assert resolved["count"] == 3


class TestWorkflowScheduler:
    def test_schedule_and_list(self):
        from core.workflow.scheduler import WorkflowScheduler

        scheduler = WorkflowScheduler()
        scheduler.schedule("job1", 60, lambda: None, name="test job")
        jobs = scheduler.list_jobs()
        assert len(jobs) == 1
        assert jobs[0]["id"] == "job1"

    def test_remove(self):
        from core.workflow.scheduler import WorkflowScheduler

        scheduler = WorkflowScheduler()
        scheduler.schedule("job1", 60, lambda: None)
        scheduler.remove("job1")
        assert scheduler.list_jobs() == []


class TestPhase5Integration:
    def test_init_core_with_all_modules(self):
        from core import init_core
        c = init_core(reload_config=True)
        assert c.has("vector_store")
        assert c.has("rag_service")
        assert c.has("conversation_memory")
        assert c.has("long_term_memory")
        assert c.has("workflow_executor")
        assert c.has("workflow_scheduler")

    def test_all_modules_exported(self):
        from core.knowledge import chunk_by_paragraphs, chunk_by_sentences, EmbeddingService, RAGService, VectorStore
        from core.memory import ConversationMemory, ConversationEntry, LongTermMemory
        from core.workflow import StepType, Workflow, WorkflowExecutor, WorkflowScheduler, WorkflowStatus, WorkflowStep
