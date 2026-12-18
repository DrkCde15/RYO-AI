"""Testes da Fase 1.4 — Model Router resiliente e provedores.

Cobre:
- Primitivas de resiliência: backoff+jitter, circuit breaker, concorrência,
  métricas, cache LRU/TTL e custos;
- Capacidades por tarefa e registry de provedores (env, fallback, usuário);
- ModelRouter: seleção por tarefa, fallback, retry, timeout, circuit breaker,
  health check com cache, concorrência, cache de respostas, métricas e streaming;
- Provedor OpenAI-compatible: retries 429/5xx, 4xx sem retry, timeout, streaming;
- Propagação real de erros (sem resposta falsa) e integração com o gateway.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
import requests

from core.ai.openai_compatible import OpenAICompatibleProvider
from core.ai.provider import (
    AIResponse,
    BaseProvider,
    ChatMessage,
    ProviderConfig,
    config_model_for_task,
    provider_capabilities,
    provider_model_for_task,
    provider_supports_task,
)
from core.ai.registry import ProviderRegistry
from core.ai.resilience import (
    CircuitBreaker,
    CircuitState,
    ConcurrencyLimiter,
    ProviderMetrics,
    ResponseCache,
    RetryPolicy,
    compute_backoff,
    estimate_cost,
    extract_usage,
)
from core.ai.router import ModelRouter
from core.exceptions import AIProviderError, AIProviderNotFoundError


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in (
        "API_GROQ",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "API_KEY",
        "FALLBACK_PROVIDER",
    ):
        monkeypatch.delenv(key, raising=False)


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


class FakeProvider(BaseProvider):
    def __init__(
        self,
        name: str = "p1",
        model: str = "m1",
        *,
        capabilities=None,
        failures: int = 0,
        fail_message: str = "",
        response_text: str = "",
        delay: float = 0.0,
        health: bool = True,
        usage: dict | None = None,
        input_cost: float = 0.0,
        output_cost: float = 0.0,
        max_concurrency: int = 8,
        timeout: int = 5,
        task_models: dict | None = None,
        stream_mode: str = "normal",
        stream_chunks: list[str] | None = None,
        raw: dict | None = None,
    ) -> None:
        kwargs = dict(
            name=name,
            base_url=f"http://{name}.local/v1",
            default_model=model,
            task_models=dict(task_models or {}),
            input_cost_per_1m=input_cost,
            output_cost_per_1m=output_cost,
            max_concurrency=max_concurrency,
            timeout=timeout,
        )
        if capabilities is not None:
            kwargs["capabilities"] = tuple(capabilities)
        config = ProviderConfig(**kwargs)
        super().__init__(config, "test-key", model)
        self.calls = 0
        self.complete_calls = 0
        self.stream_calls = 0
        self.failures_remaining = failures
        self.fail_message = fail_message or f"{name} falhou"
        self.response_text = response_text or f"resposta de {name}"
        self.delay = delay
        self.health = health
        self.health_calls = 0
        self.usage = usage
        self.raw = raw
        self.task_models = dict(task_models or {})
        self.last_system_prompt = None
        self.stream_mode = stream_mode
        self.stream_chunks = list(stream_chunks or ["a", "b"])
        self.timeout = timeout

    def chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
        self.calls += 1
        self.last_system_prompt = system_prompt
        if self.delay:
            time.sleep(self.delay)
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            raise AIProviderError(self.fail_message)
        return AIResponse(
            content=self.response_text,
            provider=self.config.name,
            model=self.model_name,
            usage=self.usage,
            raw=self.raw,
        )

    def complete(self, prompt, system_prompt=None, temperature=0.4):
        self.complete_calls += 1
        return self.chat(
            [ChatMessage("user", prompt)],
            system_prompt=system_prompt,
            temperature=temperature,
        )

    def health_check(self) -> bool:
        self.health_calls += 1
        return self.health

    def stream_chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
        self.stream_calls += 1
        self.last_system_prompt = system_prompt
        if self.stream_mode == "fail_before":
            raise AIProviderError(f"{self.config.name} stream falhou")
        if self.stream_mode == "fail_after":
            yield "parcial"
            raise RuntimeError("stream quebrou no meio")
        if self.stream_mode == "empty":
            return
        yield from self.stream_chunks


def make_router(
    providers=None,
    *,
    fallback_providers=None,
    registry=None,
    max_attempts: int = 3,
    max_delay: float = 8.0,
    base_delay: float = 0.5,
    failure_threshold: int = 3,
    recovery_timeout: float = 30.0,
    health_check_ttl: float = 60.0,
    health_check_enabled: bool = True,
    timeout: float | None = None,
    max_concurrency: int | None = None,
    concurrency_timeout: float | None = 5.0,
    cache=None,
    clock=None,
    sleep=None,
    rng=None,
) -> tuple[ModelRouter, list[float]]:
    sleeps: list[float] = []
    router = ModelRouter(
        registry,
        providers=providers,
        fallback_providers=fallback_providers,
        retry_policy=RetryPolicy(
            max_attempts=max_attempts,
            base_delay=base_delay,
            max_delay=max_delay,
            jitter=True,
        ),
        cache=cache if cache is not None else ResponseCache(enabled=False),
        failure_threshold=failure_threshold,
        recovery_timeout=recovery_timeout,
        health_check_ttl=health_check_ttl,
        health_check_enabled=health_check_enabled,
        timeout=timeout,
        max_concurrency=max_concurrency,
        concurrency_timeout=concurrency_timeout,
        clock=clock,
        sleep=lambda d: sleeps.append(d) if sleep is None else sleep(d),
        rng=rng or (lambda: 0.5),
    )
    return router, sleeps


# ---------------------------------------------------------------------------
# Primitivas de resiliência
# ---------------------------------------------------------------------------
class TestBackoff:
    def test_backoff_exponencial_com_e_sem_jitter(self):
        assert compute_backoff(0, base_delay=1.0, jitter=False) == 1.0
        assert compute_backoff(1, base_delay=1.0, jitter=False) == 2.0
        assert compute_backoff(2, base_delay=1.0, jitter=False) == 4.0
        assert compute_backoff(10, base_delay=1.0, max_delay=8.0, jitter=False) == 8.0
        assert compute_backoff(0, base_delay=2.0, max_delay=8.0, rng=lambda: 0.5) == 1.0
        assert compute_backoff(2, base_delay=2.0, max_delay=8.0, rng=lambda: 0.5) == 4.0
        assert compute_backoff(0, base_delay=2.0, max_delay=8.0, rng=lambda: 2.0) == 2.0
        assert compute_backoff(0, base_delay=2.0, max_delay=8.0, rng=lambda: -1.0) == 0.0
        assert compute_backoff(3, base_delay=0.0) == 0.0
        assert compute_backoff(3, base_delay=1.0, max_delay=0.0) == 0.0
        assert compute_backoff(2, base_delay=1.0, max_delay=8.0, rng=lambda: 0.99) <= 8.0

    def test_retry_policy_delay_delega_parametros(self):
        policy = RetryPolicy(max_attempts=4, base_delay=0.2, max_delay=1.0, jitter=True)
        assert policy.delay(0, rng=lambda: 0.5) == pytest.approx(0.1)
        assert policy.delay(1, rng=lambda: 0.5) == pytest.approx(0.2)
        assert policy.delay(5, rng=lambda: 0.5) == pytest.approx(0.5)


class TestCircuitBreaker:
    def test_abre_meia_abertura_e_reset(self):
        clock = FakeClock()
        breaker = CircuitBreaker(
            name="p:m", failure_threshold=2, recovery_timeout=10.0, clock=clock
        )
        assert breaker.state == CircuitState.CLOSED
        assert breaker.allow_request() is True
        breaker.record_failure()
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 1
        breaker.record_failure()
        assert breaker.state == CircuitState.OPEN
        assert breaker.allow_request() is False
        snap = breaker.snapshot()
        assert snap["state"] == "open"
        assert snap["failure_count"] == 2
        assert snap["failure_threshold"] == 2
        assert snap["recovery_remaining"] == pytest.approx(10.0)

        clock.advance(10.0)
        assert breaker.allow_request() is True
        assert breaker.state == CircuitState.HALF_OPEN
        # Apenas uma chamada de teste em half-open por padrão.
        assert breaker.allow_request() is False
        breaker.record_success()
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 0
        assert breaker.snapshot()["success_count"] == 1
        assert breaker.allow_request() is True

    def test_falha_em_meia_abertura_reabre_e_reset(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, recovery_timeout=5.0, clock=clock)
        breaker.record_failure()
        assert breaker.state == CircuitState.OPEN
        clock.advance(5.0)
        assert breaker.allow_request() is True
        assert breaker.state == CircuitState.HALF_OPEN
        breaker.record_failure()
        assert breaker.state == CircuitState.OPEN
        assert breaker.allow_request() is False
        clock.advance(2.0)
        assert breaker.allow_request() is False
        clock.advance(3.0)
        breaker.reset()
        assert breaker.state == CircuitState.CLOSED
        assert breaker.failure_count == 0


class TestConcurrencyLimiter:
    def test_limite_timeout_metricas_e_run(self):
        limiter = ConcurrencyLimiter(max_concurrency=2)
        lease1 = limiter.acquire()
        lease2 = limiter.acquire()
        try:
            with lease1, lease2:
                assert limiter.active == 2
                assert limiter.peak == 2
                with pytest.raises(AIProviderError, match="concorr"):
                    with limiter.acquire(timeout=0.01):
                        pass
                assert limiter.rejected == 1
        except Exception:
            raise
        assert limiter.active == 0
        assert limiter.run(lambda: 42) == 42
        snap = limiter.snapshot()
        assert snap["max_concurrency"] == 2
        assert snap["peak"] == 2
        assert snap["rejected"] == 1
        assert snap["active"] == 0


class TestUsageCostAndMetrics:
    def test_extract_usage_e_estimate_cost(self):
        assert extract_usage(None) == {
            "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0
        }
        assert extract_usage({"prompt_tokens": 10, "completion_tokens": 5}) == {
            "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15
        }
        assert extract_usage({"input_tokens": 7, "output_tokens": 3}) == {
            "prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10
        }
        assert extract_usage({"total_tokens": 99})["total_tokens"] == 99
        cost = estimate_cost(
            {"prompt_tokens": 1_000_000, "completion_tokens": 500_000},
            input_cost_per_1m=2.0,
            output_cost_per_1m=4.0,
        )
        assert cost == pytest.approx(4.0)

    def test_provider_metrics_agregacao(self):
        metrics = ProviderMetrics()
        metrics.record_request("p:m", "chat")
        metrics.record_success(
            "p:m", latency_ms=100.0,
            usage={"prompt_tokens": 10, "completion_tokens": 20},
            cost_usd=0.5,
        )
        metrics.record_request("p:m", "code")
        metrics.record_failure("p:m", latency_ms=50.0)
        metrics.record_retry()
        metrics.record_fallback()
        metrics.record_circuit_open()
        metrics.record_circuit_skipped()
        metrics.record_health(True)
        metrics.record_health(False)
        metrics.record_cache(True)
        metrics.record_cache(False)
        snap = metrics.snapshot()
        assert snap["requests"] == 2
        assert snap["successes"] == 1
        assert snap["failures"] == 1
        assert snap["retries"] == 1
        assert snap["fallbacks"] == 1
        assert snap["circuit_open"] == 1
        assert snap["circuit_skipped"] == 1
        assert snap["health_checks"] == 2
        assert snap["health_failures"] == 1
        assert snap["cache_hits"] == 1
        assert snap["cache_misses"] == 1
        assert snap["total_latency_ms"] == 150.0
        assert snap["avg_latency_ms"] == 75.0
        assert snap["prompt_tokens"] == 10
        assert snap["completion_tokens"] == 20
        assert snap["total_tokens"] == 30
        assert snap["cost_usd"] == 0.5
        assert snap["by_task"] == {"chat": 1, "code": 1}
        bucket = snap["by_provider"]["p:m"]
        assert bucket["requests"] == 2
        assert bucket["successes"] == 1
        assert bucket["failures"] == 1
        assert bucket["avg_latency_ms"] == 75.0
        assert bucket["cost_usd"] == 0.5
        assert bucket["total_tokens"] == 30


class TestResponseCache:
    def test_lru_ttl_e_chave_deterministica(self):
        clock = FakeClock()
        cache = ResponseCache(max_entries=2, ttl_seconds=10.0, clock=clock)
        assert cache.get("a") is None
        cache.set("a", 1)
        cache.set("b", 2)
        assert cache.get("a") == 1
        cache.set("c", 3)  # remove b (menos usado)
        assert cache.get("b") is None
        assert cache.get("c") == 3
        assert cache.get("a") == 1
        clock.advance(10.0)
        assert cache.get("a") is None
        assert cache.get("c") is None
        snap = cache.snapshot()
        assert snap["entries"] == 0
        assert snap["hits"] == 3
        assert snap["misses"] >= 3

        key1 = ResponseCache.make_key({"b": 2, "a": 1})
        key2 = ResponseCache.make_key({"a": 1, "b": 2})
        assert key1 == key2
        cache.clear()
        assert cache.snapshot()["entries"] == 0

    def test_cache_desabilitado(self):
        cache = ResponseCache(enabled=False)
        cache.set("a", 1)
        assert cache.get("a") is None
        assert cache.snapshot()["entries"] == 0


# ---------------------------------------------------------------------------
# Contratos de provedor e registry
# ---------------------------------------------------------------------------
class TestProviderContracts:
    def test_capacidades_e_alias_de_tarefa(self):
        bare = SimpleNamespace()
        assert provider_capabilities(bare) is None
        assert provider_supports_task(bare, "qualquer") is True
        assert provider_supports_task(bare, None) is True

        config = ProviderConfig(
            name="x", base_url="http://x", default_model="m",
            capabilities=("chat", "code"),
        )
        provider = SimpleNamespace(config=config, model_name="m")
        assert provider_capabilities(provider) == {"chat", "code"}
        assert provider_supports_task(provider, "chat") is True
        assert provider_supports_task(provider, "coding") is True
        assert provider_supports_task(provider, "text") is True
        assert provider_supports_task(provider, "vision") is False
        assert provider_supports_task(provider, "*") is True
        assert provider_supports_task(provider, None) is True

        callable_caps = SimpleNamespace(capabilities=lambda: "all")
        assert provider_supports_task(callable_caps, "vision") is True

        str_config = ProviderConfig(
            name="s", base_url="http://s", default_model="m",
            capabilities="chat, code",
        )
        assert provider_capabilities(SimpleNamespace(config=str_config)) == {"chat", "code"}

    def test_config_model_for_task_e_aliases(self):
        config = ProviderConfig(
            name="x", base_url="http://x", default_model="default",
            task_models={"chat": "chat-model", "extract": "extract-model"},
        )
        assert config_model_for_task(config, "chat", "fallback") == "chat-model"
        assert config_model_for_task(config, "text", "fallback") == "chat-model"
        assert config_model_for_task(config, "extract_json", "fallback") == "extract-model"
        assert config_model_for_task(config, "code", "fallback") == "fallback"
        assert config_model_for_task(config, None, "fallback") == "fallback"
        provider = SimpleNamespace(config=config)
        assert provider_model_for_task(provider, "chat", "f") == "chat-model"
        assert provider_model_for_task(SimpleNamespace(), "chat", "f") == "f"

    def test_base_provider_get_response_propaga_erro(self):
        class MiniProvider(BaseProvider):
            def __init__(self, fail: bool) -> None:
                super().__init__(
                    ProviderConfig(name="mini", base_url="http://m", default_model="m"),
                    "k",
                    "m",
                )
                self.fail = fail

            def chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
                if self.fail:
                    raise AIProviderError("provedor fora do ar")
                return AIResponse("ok", "mini", "m")

            def complete(self, prompt, system_prompt=None, temperature=0.4):
                return self.chat([ChatMessage("user", prompt)], system_prompt, temperature)

            def health_check(self):
                return True

        assert MiniProvider(False).get_response("oi") == "ok"
        with pytest.raises(AIProviderError, match="fora do ar"):
            MiniProvider(True).get_response("oi")
        assert MiniProvider(True).get_response("oi", image="x") == (
            "Image analysis not enabled for this flow."
        )


class TestProviderRegistry:
    def test_resolucao_env_com_fallback_e_capacidades(self, monkeypatch):
        monkeypatch.setenv("API_GROQ", "k-groq")
        monkeypatch.setenv("OPENAI_API_KEY", "k-openai")
        settings = SimpleNamespace(
            ai_provider="groq",
            fallback_provider="openai, groq, openai",
            model_name="groq/compound-mini",
        )
        registry = ProviderRegistry(settings)
        candidates = registry.resolve_candidates(None, "chat")
        assert [p.config.name for p in candidates] == ["groq", "openai"]
        primary = registry.resolve(None, "chat")
        assert primary.config.name == "groq"
        assert primary.model_name == "groq/compound-mini"
        assert [p.config.name for p in registry.resolve_fallbacks(None, "chat")] == ["openai"]

        # Provedor registrado com capacidade específica só é escolhido na tarefa.
        registry.register_provider(ProviderConfig(
            name="vision",
            base_url="http://vision.local/v1",
            default_model="vision-base",
            api_key_env="VIS_KEY",
            capabilities=("vision",),
            task_models={"vision": "vision-pro"},
        ))
        monkeypatch.setenv("VIS_KEY", "k-vis")
        vision_candidates = registry.resolve_candidates(None, "vision")
        assert [p.config.name for p in vision_candidates] == ["vision"]
        assert vision_candidates[0].model_name == "vision-pro"
        chat_names = [p.config.name for p in registry.resolve_candidates(None, "chat")]
        assert "vision" not in chat_names
        assert registry.resolve_candidates(None, "embeddings") == []

    def test_fallback_via_env_e_provedores_adicionais(self, monkeypatch):
        monkeypatch.setenv("API_GROQ", "k-groq")
        monkeypatch.setenv("OPENAI_API_KEY", "k-openai")
        monkeypatch.setenv("OPENROUTER_API_KEY", "k-or")
        settings = SimpleNamespace(
            ai_provider="groq", fallback_provider="", model_name="groq/x"
        )
        registry = ProviderRegistry(settings)
        names = [p.config.name for p in registry.resolve_candidates(None, "chat")]
        assert names[0] == "groq"
        assert "openai" in names
        assert names[-1] == "openrouter" or "openrouter" in names
        # custom não tem chave própria (API_KEY ausente).
        assert "custom" not in names

        # FALLBACK_PROVIDER (env) é respeitado quando settings está vazio.
        monkeypatch.setenv("FALLBACK_PROVIDER", "openrouter")
        settings2 = SimpleNamespace(
            ai_provider="groq", fallback_provider="", model_name="groq/x"
        )
        names2 = [
            p.config.name
            for p in ProviderRegistry(settings2).resolve_candidates(None, "chat")
        ]
        assert names2[:2] == ["groq", "openrouter"]

    def test_credenciais_do_usuario_tem_precedencia(self, monkeypatch):
        monkeypatch.setenv("API_GROQ", "k-groq")

        import memory

        def fake_credentials(username):
            if username == "alice":
                return {
                    "provider": "openai",
                    "api_key": "user-key",
                    "model_name": "gpt-user",
                    "base_url": "http://user.local/v1",
                }
            return None

        monkeypatch.setattr(memory, "obter_credenciais_ia", fake_credentials)
        settings = SimpleNamespace(
            ai_provider="groq", fallback_provider="", model_name="groq/x"
        )
        registry = ProviderRegistry(settings)
        candidates = registry.resolve_candidates("alice", "chat")
        assert candidates[0].config.name == "openai"
        assert candidates[0].api_key == "user-key"
        assert candidates[0].model_name == "gpt-user"
        assert candidates[0].config.base_url == "http://user.local/v1"
        assert candidates[1].config.name == "groq"

        other = registry.resolve("bob", "chat")
        assert other.config.name == "groq"

    def test_sem_credenciais_nao_resolve_e_provedor_desconhecido(self):
        settings = SimpleNamespace(
            ai_provider="groq", fallback_provider="", model_name="groq/x"
        )
        registry = ProviderRegistry(settings)
        assert registry.resolve(None, "chat") is None
        assert registry.resolve_candidates(None, "chat") == []
        with pytest.raises(AIProviderNotFoundError):
            registry.create_provider("inexistente", "k")


# ---------------------------------------------------------------------------
# ModelRouter
# ---------------------------------------------------------------------------
class TestModelRouterSelectionAndFallback:
    def test_selecao_por_tarefa_e_sem_candidatos(self):
        p_chat = FakeProvider("chat", "m1", capabilities=("chat",))
        p_code = FakeProvider("code", "m2", capabilities=("code",), response_text="codigo")
        router, _ = make_router([p_chat, p_code])

        assert router.chat([ChatMessage("user", "oi")]).content == p_chat.response_text
        assert p_chat.calls == 1 and p_code.calls == 0
        result = router.complete("faça", task="code")
        assert result.content == "codigo"
        assert p_code.complete_calls == 1 and p_chat.complete_calls == 0
        with pytest.raises(AIProviderNotFoundError):
            router.chat([ChatMessage("user", "oi")], task="vision")
        with pytest.raises(AIProviderNotFoundError):
            list(router.stream_chat([ChatMessage("user", "oi")], task="vision"))

        empty_router, _ = make_router([])
        with pytest.raises(AIProviderNotFoundError):
            empty_router.chat([ChatMessage("user", "oi")])

    def test_ordem_registro_fallback_direto_e_alias(self):
        p1 = FakeProvider("one", "m")
        p2 = FakeProvider("two", "m")
        p3 = FakeProvider("three", "m")
        router, _ = make_router(
            {"alias-one": p1, "alias-two": p2}, fallback_providers=[p3]
        )
        resolved = router._resolve_candidates(None, "chat")
        assert [c.provider.config.name for c in resolved] == ["one", "two", "three"]
        assert router._provider_key(resolved[0]) == "alias-one:m"

        fallback_fail = FakeProvider("bad", "m", failures=99)
        good = FakeProvider("good", "m", response_text="ok")
        router2, _ = make_router([fallback_fail], fallback_providers=[good])
        assert router2.chat([ChatMessage("user", "oi")]).content == "ok"

    def test_registry_resolve_uma_vez_e_usa_fallback_mesmo_com_erro_ou_none(self):
        p1 = FakeProvider("reg1", "m")
        p2 = FakeProvider("reg2", "m", response_text="fallback")

        class RegistryStub:
            def __init__(self, candidates, raise_on_resolve=False, return_none=False):
                self.candidates = candidates
                self.resolve_calls = 0
                self.candidate_calls = 0
                self.raise_on_resolve = raise_on_resolve
                self.return_none = return_none

            def resolve(self, username=None, task="chat"):
                self.resolve_calls += 1
                if self.raise_on_resolve:
                    raise RuntimeError("resolve quebrou")
                if self.return_none:
                    return None
                return self.candidates[0]

            def resolve_candidates(self, username=None, task="chat"):
                self.candidate_calls += 1
                return list(self.candidates)

            def list_providers(self):
                return ["reg1", "reg2"]

        for raise_err, return_none in ((True, False), (False, True)):
            stub = RegistryStub([p1, p2], raise_on_resolve=raise_err, return_none=return_none)
            router, _ = make_router([], registry=stub)
            assert [c.provider.config.name for c in router._resolve_candidates("u", "chat")] == [
                "reg1", "reg2"
            ]
            assert stub.resolve_calls == 1
            assert stub.candidate_calls == 1

        # resolve() devolvendo só o primário e resolve_candidates vazio.
        class OnlyPrimary:
            def resolve(self, username=None, task="chat"):
                return p1

            def resolve_candidates(self, username=None, task="chat"):
                return []

        router3, _ = make_router([], registry=OnlyPrimary())
        assert [c.provider.config.name for c in router3._resolve_candidates(None, "chat")] == ["reg1"]
        assert "providers" in router3.stats()

    def test_registry_stub_respeita_capacidades(self):
        p_chat = FakeProvider("c", "m", capabilities=("chat",))
        p_code = FakeProvider("k", "m", capabilities=("code",))

        class RegistryStub:
            def resolve(self, username=None, task="chat"):
                return p_chat

            def resolve_candidates(self, username=None, task="chat"):
                return [p_chat, p_code]

        router, _ = make_router([], registry=RegistryStub())
        router.complete("x", task="code")
        assert p_code.complete_calls == 1
        assert p_chat.complete_calls == 0

    def test_retry_com_backoff_jitter_e_sucesso(self):
        p = FakeProvider("p", "m", failures=1, response_text="ok")
        router, sleeps = make_router([p], max_attempts=3, base_delay=0.2)
        response = router.chat([ChatMessage("user", "oi")])
        assert response.content == "ok"
        assert p.calls == 2
        assert sleeps == [pytest.approx(0.1)]
        snap = router.metrics.snapshot()
        assert snap["requests"] == 2
        assert snap["successes"] == 1
        assert snap["failures"] == 1
        assert snap["retries"] == 1
        assert snap["fallbacks"] == 0
        assert router.last_provider is p

    def test_retry_esgota_e_faz_fallback(self):
        bad = FakeProvider("bad", "m", failures=99, fail_message="indisponivel")
        good = FakeProvider("good", "m", response_text="fallback-ok")
        router, sleeps = make_router(
            [bad], fallback_providers=[good], max_attempts=2, base_delay=0.4
        )
        response = router.chat([ChatMessage("user", "oi")])
        assert response.content == "fallback-ok"
        assert bad.calls == 2
        assert good.calls == 1
        assert len(sleeps) == 1
        assert sleeps[0] == pytest.approx(0.2)
        snap = router.metrics.snapshot()
        assert snap["requests"] == 3
        assert snap["failures"] == 2
        assert snap["successes"] == 1
        assert snap["retries"] == 1
        assert snap["fallbacks"] == 1
        assert router.last_provider is good

    def test_todos_falham_erro_explicito(self):
        p1 = FakeProvider("p1", "m", failures=99, fail_message="erro1")
        p2 = FakeProvider("p2", "m", failures=99, fail_message="erro2")
        router, _ = make_router([p1, p2], max_attempts=1)
        with pytest.raises(AIProviderError, match="Todos os provedores falharam"):
            router.chat([ChatMessage("user", "oi")])
        with pytest.raises(AIProviderError, match="erro2"):
            router.complete("x")

    def test_resposta_invalida_do_provedor_e_falha(self):
        class InvalidProvider(FakeProvider):
            def chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
                self.calls += 1
                return "não é AIResponse"

        router, _ = make_router([InvalidProvider()], max_attempts=1)
        with pytest.raises(AIProviderError, match="resposta inválida"):
            router.chat([ChatMessage("user", "oi")])


class TestModelRouterResilience:
    def test_circuit_breaker_abre_ignora_e_recupera(self):
        clock = FakeClock()
        bad = FakeProvider("bad", "m", failures=99)
        good = FakeProvider("good", "m", response_text="bom")
        router, _ = make_router(
            [bad],
            fallback_providers=[good],
            max_attempts=1,
            failure_threshold=1,
            recovery_timeout=10.0,
            clock=clock,
        )
        assert router.chat([ChatMessage("user", "oi")]).content == "bom"
        assert bad.calls == 1
        assert router._breaker_for("bad:m").state == CircuitState.OPEN
        snap1 = router.metrics.snapshot()
        assert snap1["circuit_open"] == 1

        # Segunda chamada ignora o provedor aberto e usa fallback.
        assert router.chat([ChatMessage("user", "oi")]).content == "bom"
        assert bad.calls == 1
        assert good.calls == 2
        snap2 = router.metrics.snapshot()
        assert snap2["circuit_skipped"] == 1
        assert snap2["fallbacks"] == 2

        # Após recovery_timeout o breaker vai a half-open e aceita sucesso.
        clock.advance(10.0)
        bad.failures_remaining = 0
        bad.response_text = "recuperado"
        assert router.chat([ChatMessage("user", "oi")]).content == "recuperado"
        assert bad.calls == 2
        assert router._breaker_for("bad:m").state == CircuitState.CLOSED
        assert good.calls == 2

        router.reset_circuits()
        assert router._breaker_for("bad:m").state == CircuitState.CLOSED

    def test_health_check_com_cache_ttl_e_fallback(self):
        clock = FakeClock()
        unhealthy = FakeProvider("sick", "m", health=False)
        healthy = FakeProvider("ok", "m", response_text="saudavel")
        router, _ = make_router(
            [unhealthy],
            fallback_providers=[healthy],
            max_attempts=1,
            health_check_ttl=10.0,
            clock=clock,
        )
        assert router.chat([ChatMessage("user", "oi")]).content == "saudavel"
        assert unhealthy.calls == 0
        assert unhealthy.health_calls == 1
        assert healthy.health_calls == 1
        snap = router.metrics.snapshot()
        assert snap["health_checks"] == 2
        assert snap["health_failures"] == 1

        # Dentro do TTL: cache evita novo health check.
        clock.advance(5.0)
        router.chat([ChatMessage("user", "oi")])
        assert unhealthy.health_calls == 1
        assert healthy.health_calls == 1

        # Expirou o TTL de ambos: refaz health check.
        clock.advance(6.0)
        router.chat([ChatMessage("user", "oi")])
        assert unhealthy.health_calls == 2
        assert healthy.health_calls == 2
        assert router.metrics.snapshot()["health_checks"] == 4

        health = router.get_health()
        assert health["sick:m"]["healthy"] is False
        assert health["sick:m"]["age_seconds"] >= 0.0

        # force ignora cache; clear limpa cache.
        assert router.check_health(unhealthy, force=True) is False
        assert unhealthy.health_calls == 3
        assert router.metrics.snapshot()["health_checks"] == 5
        router.clear_health_cache()
        assert router.get_health() == {}

        # Health check desabilitado não consulta provedor.
        router2, _ = make_router(
            [unhealthy], health_check_enabled=False, max_attempts=1
        )
        unhealthy.failures_remaining = 0
        unhealthy.response_text = "sem-health"
        assert router2.chat([ChatMessage("user", "oi")]).content == "sem-health"
        assert unhealthy.health_calls == 3

    def test_timeout_e_erro_claro(self):
        slow = FakeProvider("slow", "m", delay=0.15)
        router, _ = make_router(
            [slow], max_attempts=1, timeout=0.02, recovery_timeout=100.0
        )
        with pytest.raises(AIProviderError, match="Timeout"):
            router.chat([ChatMessage("user", "oi")])
        assert slow.calls == 1
        assert router.metrics.snapshot()["failures"] == 1

    def test_timeout_permite_fallback(self):
        slow = FakeProvider("slow", "m", delay=0.15)
        fast = FakeProvider("fast", "m", response_text="rapido")
        router, _ = make_router(
            [slow],
            fallback_providers=[fast],
            max_attempts=1,
            timeout=0.02,
            recovery_timeout=100.0,
        )
        assert router.chat([ChatMessage("user", "oi")]).content == "rapido"
        assert fast.calls == 1

    def test_concorrencia_limite_e_fallback(self):
        blocked = FakeProvider("blocked", "m", max_concurrency=1)
        fallback = FakeProvider("fallback", "m", response_text="livre")
        router, _ = make_router(
            [blocked],
            fallback_providers=[fallback],
            max_attempts=2,
            base_delay=0.0,
            concurrency_timeout=0.01,
        )
        limiter = router._limiter_for("blocked:m", blocked)
        lease = limiter.acquire(timeout=0.01)
        lease.__enter__()
        try:
            assert router.chat([ChatMessage("user", "oi")]).content == "livre"
            assert blocked.calls == 0
            assert fallback.calls == 1
            assert limiter.rejected == 2  # duas tentativas no provedor bloqueado
            assert limiter.active == 1
        finally:
            lease.__exit__(None, None, None)
        assert limiter.active == 0

        blocked.response_text = "bloqueado-livre"
        assert router.chat([ChatMessage("user", "oi")]).content == "bloqueado-livre"
        assert blocked.calls == 1
        assert fallback.calls == 1
        assert limiter.peak == 1

    def test_cache_respostas_clona_e_metricas(self):
        clock = FakeClock()
        cache = ResponseCache(enabled=True, ttl_seconds=60.0, max_entries=10, clock=clock)
        p = FakeProvider(
            "p", "m",
            response_text="cacheado",
            usage={"prompt_tokens": 3, "completion_tokens": 4},
            raw={"nested": [1]},
        )
        router, _ = make_router([p], cache=cache)
        messages = [ChatMessage("user", "oi")]
        first = router.chat(messages, username="u", system_prompt="sys", temperature=0.2)
        assert first.content == "cacheado"
        assert p.calls == 1
        first.raw["nested"].append(2)
        second = router.chat(messages, username="u", system_prompt="sys", temperature=0.2)
        assert second.content == "cacheado"
        assert second.raw == {"nested": [1]}  # clone isolado
        assert p.calls == 1
        snap = router.metrics.snapshot()
        assert snap["cache_misses"] == 1
        assert snap["cache_hits"] == 1

        # Parâmetros diferentes => chave diferente.
        router.chat(messages, username="u", system_prompt="sys", temperature=0.9)
        assert p.calls == 2
        # use_cache=False ignora cache e não registra hit/miss.
        router.chat(messages, username="u", system_prompt="sys", temperature=0.2, use_cache=False)
        assert p.calls == 3
        assert router.metrics.snapshot()["cache_hits"] == 1

        # complete também usa cache.
        assert router.complete("prompt", username="u").content == "cacheado"
        assert router.complete("prompt", username="u").content == "cacheado"
        assert p.complete_calls == 1
        router.clear_cache()
        assert router.cache.snapshot()["entries"] == 0

    def test_metricas_tokens_custo_e_stats(self):
        p = FakeProvider(
            "cost", "cmodel",
            usage={"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
            input_cost=2.0,
            output_cost=4.0,
        )
        router, _ = make_router([p], max_attempts=1)
        router.chat([ChatMessage("user", "oi")])
        snap = router.metrics.snapshot()
        assert snap["prompt_tokens"] == 1000
        assert snap["completion_tokens"] == 500
        assert snap["total_tokens"] == 1500
        assert snap["cost_usd"] == pytest.approx(0.004)
        bucket = snap["by_provider"]["cost"]
        assert bucket["cost_usd"] == pytest.approx(0.004)
        assert bucket["latency_ms"] >= 0.0
        assert snap["by_task"] == {"chat": 1}

        stats = router.stats()
        assert stats["metrics"] == snap
        assert "cost:cmodel" in stats["circuit_breakers"]
        assert "cost:cmodel" in stats["concurrency"]
        assert stats["retry_policy"]["max_attempts"] == 1
        assert stats["cache"]["enabled"] is False


class TestModelRouterStreaming:
    def test_streaming_sucesso_e_metricas(self):
        p = FakeProvider("p", "m", stream_chunks=["ol", "a"])
        router, _ = make_router([p], max_attempts=1)
        chunks = list(router.stream_chat([ChatMessage("user", "oi")]))
        assert chunks == ["ol", "a"]
        assert p.stream_calls == 1
        assert router.last_provider is p
        snap = router.metrics.snapshot()
        assert snap["requests"] == 1
        assert snap["successes"] == 1
        assert snap["failures"] == 0

    def test_streaming_vazio_conta_sucesso(self):
        p = FakeProvider("p", "m", stream_mode="empty")
        router, _ = make_router([p], max_attempts=1)
        assert list(router.stream_chat([ChatMessage("user", "oi")])) == []
        assert router.metrics.snapshot()["successes"] == 1
        assert router.last_provider is p

    def test_streaming_fallback_antes_de_emitir(self):
        bad = FakeProvider("bad", "m", stream_mode="fail_before")
        good = FakeProvider("good", "m", stream_chunks=["x", "y"])
        router, sleeps = make_router(
            [bad], fallback_providers=[good], max_attempts=2, base_delay=0.2
        )
        chunks = list(router.stream_chat([ChatMessage("user", "oi")]))
        assert chunks == ["x", "y"]
        assert bad.stream_calls == 2
        assert good.stream_calls == 1
        assert len(sleeps) == 1
        snap = router.metrics.snapshot()
        assert snap["failures"] == 2
        assert snap["successes"] == 1
        assert snap["retries"] == 1
        assert snap["fallbacks"] == 1

    def test_streaming_erro_apos_emitir_nao_reinicia_nem_faz_fallback(self):
        bad = FakeProvider("bad", "m", stream_mode="fail_after")
        good = FakeProvider("good", "m", stream_chunks=["x"])
        router, _ = make_router(
            [bad], fallback_providers=[good], max_attempts=3, base_delay=0.0
        )
        generator = router.stream_chat([ChatMessage("user", "oi")])
        assert next(generator) == "parcial"
        with pytest.raises(AIProviderError, match="streaming"):
            next(generator)
        assert bad.stream_calls == 1
        assert good.stream_calls == 0
        snap = router.metrics.snapshot()
        assert snap["successes"] == 1
        assert snap["failures"] == 1
        # O breaker registra a falha do stream interrompido.
        assert router._breaker_for("bad:m").failure_count == 1


# ---------------------------------------------------------------------------
# Provedor OpenAI-compatible (transporte)
# ---------------------------------------------------------------------------
class FakeHTTPResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: dict | None = None,
        headers: dict | None = None,
        lines: list | None = None,
        line_error_at: int | None = None,
    ) -> None:
        self.status_code = status_code
        self.payload = payload or {}
        self.headers = headers or {}
        self.lines = lines or []
        self.line_error_at = line_error_at
        self.closed = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status_code < 400

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"HTTP {self.status_code}", response=self
            )

    def json(self) -> dict:
        return self.payload

    def iter_lines(self, decode_unicode: bool = False):
        for index, line in enumerate(self.lines):
            if self.line_error_at is not None and index == self.line_error_at:
                raise requests.ConnectionError("conexão caiu no meio do stream")
            yield line

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False


def make_http_provider(**overrides) -> OpenAICompatibleProvider:
    config = ProviderConfig(
        name="mock",
        base_url="http://mock.local/v1",
        default_model="mock-model",
        api_key_env="",
        timeout=5,
        max_retries=3,
        rate_limit_rpm=10000,
        retry_base_delay=0.1,
        retry_max_delay=0.5,
    )
    for key, value in overrides.items():
        setattr(config, key, value)
    return OpenAICompatibleProvider(config, "api-key-test", "mock-model")


@pytest.fixture
def patched_http(monkeypatch):
    from core.ai import openai_compatible as mod

    sleeps: list[float] = []
    fake_time = SimpleNamespace(
        sleep=lambda seconds: sleeps.append(seconds),
        monotonic=time.monotonic,
    )
    monkeypatch.setattr(mod, "time", fake_time)
    return mod, sleeps


class TestOpenAICompatibleTransport:
    def test_chat_sucesso_e_payload(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        response = FakeHTTPResponse(
            200,
            {
                "choices": [{"message": {"content": "olá"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5},
            },
        )
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            return response

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        result = provider.chat(
            [ChatMessage("user", "oi")],
            system_prompt="sistema",
            temperature=0.3,
            max_tokens=50,
        )
        assert result.content == "olá"
        assert result.provider == "mock"
        assert result.model == "mock-model"
        assert result.usage == {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}
        assert sleeps == []
        url, kwargs = calls[0]
        assert url == "http://mock.local/v1/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer api-key-test"
        assert kwargs["json"]["model"] == "mock-model"
        assert kwargs["json"]["messages"] == [
            {"role": "system", "content": "sistema"},
            {"role": "user", "content": "oi"},
        ]
        assert kwargs["json"]["temperature"] == 0.3
        assert kwargs["json"]["max_tokens"] == 50
        assert kwargs["timeout"] == 5

    def test_chat_429_respeita_retry_after_e_depois_sucesso(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        responses = [
            FakeHTTPResponse(429, headers={"Retry-After": "0.02"}),
            FakeHTTPResponse(200, {"choices": [{"message": {"content": "ok"}}]}),
        ]
        calls = []

        def fake_post(url, **kwargs):
            calls.append(kwargs)
            return responses.pop(0)

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        assert provider.chat([ChatMessage("user", "oi")]).content == "ok"
        assert len(calls) == 2
        assert sleeps == [0.02]

    def test_chat_429_esgota_tentativas(self, patched_http, monkeypatch):
        mod, sleeps = patched_http

        monkeypatch.setattr(
            mod.requests, "post",
            lambda url, **kwargs: FakeHTTPResponse(429, headers={"Retry-After": "0.01"}),
        )
        provider = make_http_provider()
        with pytest.raises(AIProviderError, match="429"):
            provider.chat([ChatMessage("user", "oi")])
        assert len(sleeps) == 2
        assert sleeps == [0.01, 0.01]

    def test_chat_500_retry_e_depois_sucesso(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        responses = [
            FakeHTTPResponse(500),
            FakeHTTPResponse(200, {"choices": [{"message": {"content": "recuperou"}}]}),
        ]
        monkeypatch.setattr(
            mod.requests, "post", lambda url, **kwargs: responses.pop(0)
        )
        provider = make_http_provider()
        assert provider.chat([ChatMessage("user", "oi")]).content == "recuperou"
        assert len(sleeps) == 1
        assert 0.0 <= sleeps[0] <= 0.5

    def test_chat_500_esgota_retries(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        counter = {"n": 0}

        def fake_post(url, **kwargs):
            counter["n"] += 1
            return FakeHTTPResponse(503)

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        with pytest.raises(AIProviderError, match="HTTP 503"):
            provider.chat([ChatMessage("user", "oi")])
        assert counter["n"] == 3
        assert len(sleeps) == 2

    def test_chat_4xx_nao_repete(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        calls = []

        def fake_post(url, **kwargs):
            calls.append(url)
            return FakeHTTPResponse(400)

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        with pytest.raises(AIProviderError, match="HTTP 400"):
            provider.chat([ChatMessage("user", "oi")])
        assert len(calls) == 1
        assert sleeps == []

    def test_chat_timeout_propaga_erro(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        counter = {"n": 0}

        def fake_post(url, **kwargs):
            counter["n"] += 1
            raise requests.Timeout("tempo esgotado")

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        with pytest.raises(AIProviderError, match="tempo esgotado"):
            provider.chat([ChatMessage("user", "oi")])
        assert counter["n"] == 3
        assert len(sleeps) == 2

    def test_stream_chat_emite_deltas_e_para_em_done(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        lines = [
            b"",
            b'data: {"choices": [{"delta": {"content": "ol"}}]}',
            b"data: lixo-nao-json",
            b'data: {"choices": [{"delta": {"content": "a"}}]}',
            b"data: [DONE]",
            b'data: {"choices": [{"delta": {"content": "ignorado"}}]}',
        ]
        response = FakeHTTPResponse(200, lines=lines)
        calls = []

        def fake_post(url, **kwargs):
            calls.append(kwargs)
            return response

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        assert list(provider.stream_chat([ChatMessage("user", "oi")])) == ["ol", "a"]
        assert calls[0]["json"]["stream"] is True
        assert response.closed is True
        assert sleeps == []

    def test_stream_chat_429_e_retry(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        responses = [
            FakeHTTPResponse(429, headers={"Retry-After": "0.03"}),
            FakeHTTPResponse(200, lines=[
                b'data: {"choices": [{"delta": {"content": "ok"}}]}',
                b"data: [DONE]",
            ]),
        ]
        calls = []

        def fake_post(url, **kwargs):
            calls.append(url)
            return responses.pop(0)

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        assert list(provider.stream_chat([ChatMessage("user", "oi")])) == ["ok"]
        assert len(calls) == 2
        assert sleeps == [0.03]

    def test_stream_chat_erro_apos_emitir_nao_repete(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        response = FakeHTTPResponse(200, lines=[
            b'data: {"choices": [{"delta": {"content": "a"}}]}',
            b'data: {"choices": [{"delta": {"content": "b"}}]}',
        ], line_error_at=1)
        calls = []

        def fake_post(url, **kwargs):
            calls.append(url)
            return response

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        generator = provider.stream_chat([ChatMessage("user", "oi")])
        assert next(generator) == "a"
        with pytest.raises(AIProviderError, match="conexão caiu"):
            next(generator)
        assert len(calls) == 1
        assert sleeps == []

    def test_stream_chat_4xx_falha_explicita(self, patched_http, monkeypatch):
        mod, sleeps = patched_http
        calls = []

        def fake_post(url, **kwargs):
            calls.append(url)
            return FakeHTTPResponse(401)

        monkeypatch.setattr(mod.requests, "post", fake_post)
        provider = make_http_provider()
        with pytest.raises(AIProviderError):
            list(provider.stream_chat([ChatMessage("user", "oi")]))
        assert len(calls) == 1
        assert sleeps == []

    def test_health_check(self, patched_http, monkeypatch):
        mod, _ = patched_http
        calls = []

        def fake_get(url, **kwargs):
            calls.append((url, kwargs))
            return SimpleNamespace(ok=True)

        monkeypatch.setattr(mod.requests, "get", fake_get)
        provider = make_http_provider()
        assert provider.health_check() is True
        assert calls[0][0] == "http://mock.local/v1/models"
        assert calls[0][1]["headers"]["Authorization"] == "Bearer api-key-test"

        def fail_get(url, **kwargs):
            raise requests.ConnectionError("offline")

        monkeypatch.setattr(mod.requests, "get", fail_get)
        assert provider.health_check() is False


# ---------------------------------------------------------------------------
# Integração com o AI Gateway
# ---------------------------------------------------------------------------
class TestGatewayIntegration:
    def _gateway(self):
        from core.ai.gateway import AIGatewayModule
        from core.container import Container
        from core.events import EventBus

        settings = SimpleNamespace(
            ai_provider="groq",
            fallback_provider="",
            model_name="groq/compound-mini",
        )
        container = Container(settings, EventBus())
        gateway = AIGatewayModule(container)
        gateway.init()
        return gateway, container

    def test_chat_stream_status_preservando_monkeypatch_de_resolve(self):
        from core.events import Events

        gateway, container = self._gateway()
        events = []
        container.event_bus.subscribe(Events.AI_RESPONSE, lambda e: events.append(e))
        fake = FakeProvider("fake", "fake-model", response_text="olá do fake")
        # Compatível com o monkeypatch existente dos testes desktop:
        gateway.registry.resolve = lambda username=None, task="chat": fake

        assert gateway.get_status("alice") == {
            "disponivel": True,
            "modelo": "fake-model",
            "provedor": "fake",
        }

        response = gateway.chat([ChatMessage("user", "oi")], username="alice")
        assert response.content == "olá do fake"
        assert "RYO" in fake.last_system_prompt
        assert events and events[-1].data == {
            "provider": "fake",
            "model": "fake-model",
            "length": len("olá do fake"),
        }

        assert gateway.complete("oi", username="alice") == "olá do fake"

        fake.stream_chunks = ["a", "b"]
        chunks = list(gateway.stream_chat([ChatMessage("user", "oi")], username="alice"))
        assert chunks == ["a", "b"]
        assert events[-1].data["length"] == 2
        assert gateway.get_router_status()["metrics"]["successes"] >= 1

    def test_sem_provedor_erro_claro_e_erro_de_provedor_propagado(self):
        gateway, _ = self._gateway()
        gateway.registry.resolve = lambda username=None, task="chat": None
        gateway.registry.resolve_candidates = lambda username=None, task="chat": []
        assert gateway.get_status() == {"disponivel": False}
        with pytest.raises(RuntimeError, match="No AI provider available"):
            gateway.chat([ChatMessage("user", "oi")])
        with pytest.raises(RuntimeError, match="No AI provider available"):
            list(gateway.stream_chat([ChatMessage("user", "oi")]))

        failing = FakeProvider("broken", "m", failures=99, fail_message="provedor caiu")
        gateway.registry.resolve = lambda username=None, task="chat": failing
        with pytest.raises(AIProviderError, match="provedor caiu"):
            gateway.chat([ChatMessage("user", "oi")])
