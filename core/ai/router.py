from __future__ import annotations

import copy
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from core.ai.provider import (
    AIResponse,
    BaseProvider,
    ChatMessage,
    provider_supports_task,
)
from core.ai.resilience import (
    CircuitBreaker,
    CircuitState,
    ConcurrencyLimiter,
    ProviderMetrics,
    ResponseCache,
    RetryPolicy,
    estimate_cost,
    extract_usage,
)
from core.exceptions import AIProviderError, AIProviderNotFoundError

logger = logging.getLogger(__name__)

_TASK_ALIASES = {
    "text": "chat",
    "completion": "complete",
    "streaming": "stream",
    "extraction": "extract",
    "extract_json": "extract",
    "code_generation": "code",
    "coding": "code",
}


@dataclass
class _Candidate:
    provider: Any
    alias: str | None = None


def _clone_response(response: AIResponse) -> AIResponse:
    usage = dict(response.usage) if isinstance(response.usage, dict) else response.usage
    raw = copy.deepcopy(response.raw) if isinstance(response.raw, dict) else response.raw
    return AIResponse(
        content=response.content,
        provider=response.provider,
        model=response.model,
        usage=usage,
        raw=raw,
    )


class ModelRouter:
    """Roteador resiliente de modelos/provedores.

    Responsabilidades:
    - seleção por tarefa e capacidades declaradas no provedor/config;
    - fallback ordenado entre provedores;
    - circuit breaker por provedor/modelo;
    - retry com backoff exponencial + jitter;
    - timeout, limite de concorrência e health check com cache;
    - métricas de latência, tokens, custo, retries e fallbacks;
    - cache opcional de respostas (LRU + TTL).
    """

    def __init__(
        self,
        registry: Any = None,
        *,
        providers: Sequence[Any] | Mapping[str, Any] | None = None,
        fallback_providers: Sequence[Any] | None = None,
        retry_policy: RetryPolicy | None = None,
        cache: ResponseCache | None = None,
        metrics: ProviderMetrics | None = None,
        failure_threshold: int | None = None,
        recovery_timeout: float | None = None,
        health_check_ttl: float | None = None,
        timeout: float | None = None,
        max_concurrency: int | None = None,
        concurrency_timeout: float | None = 5.0,
        health_check_enabled: bool = True,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        rng: Callable[[], float] | None = None,
    ) -> None:
        settings = None
        try:
            from core.config import get_settings

            settings = get_settings()
        except Exception:
            settings = None

        def setting(name: str, default: Any) -> Any:
            if settings is None:
                return default
            value = getattr(settings, name, None)
            return default if value is None else value

        self._registry = registry
        self._metrics = metrics or ProviderMetrics()
        self._retry_policy = retry_policy or RetryPolicy(
            max_attempts=max(1, int(setting("ai_retry_max_attempts", 3))),
            base_delay=max(0.0, float(setting("ai_retry_base_delay", 0.5))),
            max_delay=max(0.0, float(setting("ai_retry_max_delay", 8.0))),
            jitter=True,
        )
        if cache is None:
            cache = ResponseCache(
                enabled=bool(setting("ai_cache_enabled", False)),
                ttl_seconds=float(setting("ai_cache_ttl_seconds", 300)),
                max_entries=int(setting("ai_cache_max_entries", 128)),
            )
        self._cache = cache
        self._failure_threshold = max(
            1, int(
                failure_threshold
                if failure_threshold is not None
                else setting("ai_circuit_failure_threshold", 3)
            )
        )
        self._recovery_timeout = max(
            0.0, float(
                recovery_timeout
                if recovery_timeout is not None
                else setting("ai_circuit_recovery_seconds", 30.0)
            )
        )
        self._health_check_ttl = max(
            0.0, float(
                health_check_ttl
                if health_check_ttl is not None
                else setting("ai_health_check_ttl_seconds", 60.0)
            )
        )
        self._timeout = float(timeout) if timeout is not None else None
        self._max_concurrency = max(
            1, int(
                max_concurrency
                if max_concurrency is not None
                else setting("ai_max_concurrency", 8)
            )
        )
        self._concurrency_timeout = (
            max(0.0, float(concurrency_timeout))
            if concurrency_timeout is not None
            else None
        )
        self._health_check_enabled = bool(health_check_enabled)
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._rng = rng

        self._lock = threading.Lock()
        self._primary_candidates: list[_Candidate] = []
        self._fallback_candidates: list[_Candidate] = []
        self._task_overrides: dict[int, set[str]] = {}
        self._breakers: dict[str, CircuitBreaker] = {}
        self._limiters: dict[str, ConcurrencyLimiter] = {}
        self._health_cache: dict[str, tuple[float, bool]] = {}
        self._last_provider: Any = None

        if isinstance(providers, Mapping):
            for name, provider in providers.items():
                self.register_provider(str(name), provider)
        elif providers:
            for provider in providers:
                self.register_provider(provider)
        if fallback_providers:
            for provider in fallback_providers:
                self.register_provider(provider, fallback=True)

    # ------------------------------------------------------------------
    # Registro e candidatos
    # ------------------------------------------------------------------
    @property
    def metrics(self) -> ProviderMetrics:
        return self._metrics

    @property
    def cache(self) -> ResponseCache:
        return self._cache

    @property
    def retry_policy(self) -> RetryPolicy:
        return self._retry_policy

    @property
    def last_provider(self) -> Any:
        return self._last_provider

    def register_provider(
        self,
        provider_or_name: Any,
        provider: Any | None = None,
        *,
        fallback: bool = False,
        tasks: Sequence[str] | str | None = None,
    ) -> None:
        """Registra provedor direto (opcionalmente com alias e tarefas)."""
        if provider is not None:
            alias = str(provider_or_name)
            instance = provider
        else:
            alias = None
            instance = provider_or_name
        if instance is None:
            raise ValueError("provider não pode ser None")
        candidate = _Candidate(provider=instance, alias=alias)
        with self._lock:
            if fallback:
                self._fallback_candidates.append(candidate)
            else:
                self._primary_candidates.append(candidate)
            if tasks is not None:
                if isinstance(tasks, str):
                    parsed = {tasks.strip().lower()}
                else:
                    parsed = {str(t).strip().lower() for t in tasks if str(t).strip()}
                self._task_overrides[id(instance)] = parsed
        return None

    def _provider_config(self, candidate: _Candidate) -> Any:
        return getattr(candidate.provider, "config", None)

    def _provider_name(self, candidate: _Candidate) -> str:
        if candidate.alias:
            return candidate.alias
        config = self._provider_config(candidate)
        name = getattr(config, "name", None) if config is not None else None
        if name:
            return str(name)
        return type(candidate.provider).__name__

    def _provider_model(self, candidate: _Candidate) -> str:
        provider = candidate.provider
        model = getattr(provider, "model_name", None)
        if not model:
            config = self._provider_config(candidate)
            model = getattr(config, "default_model", "") if config is not None else ""
        return str(model or "")

    def _provider_key(self, candidate: _Candidate) -> str:
        name = self._provider_name(candidate)
        model = self._provider_model(candidate)
        return f"{name}:{model}" if model else name

    def _identity(self, candidate: _Candidate) -> tuple[str, str, str]:
        config = self._provider_config(candidate)
        base_url = str(getattr(config, "base_url", "") or "") if config is not None else ""
        name = self._provider_name(candidate)
        model = self._provider_model(candidate)
        if config is None and not candidate.alias:
            # Provedores/fakes sem config nem alias precisam de identidade
            # própria para não serem deduplicados entre si.
            name = f"{name}#{id(candidate.provider)}"
        return (name, model, base_url)

    def _supports_task(self, candidate: _Candidate, task: str | None) -> bool:
        override = self._task_overrides.get(id(candidate.provider))
        if override is not None:
            normalized = str(task or "chat").strip().lower()
            target = _TASK_ALIASES.get(normalized, normalized)
            if not override or "*" in override or "all" in override:
                return True
            return target in override or normalized in override
        return provider_supports_task(candidate.provider, task)

    def _registry_candidates(self, username: str | None, task: str) -> list[_Candidate]:
        if self._registry is None:
            return []
        result: list[_Candidate] = []
        # A resolução primária passa por registry.resolve(username, task=...)
        # para preservar pontos de monkeypatch/contratos existentes.
        try:
            primary = self._registry.resolve(username, task=task)
        except Exception as exc:
            logger.warning("Falha ao resolver provedor primário: %s", exc)
            primary = None
        if primary is not None:
            result.append(_Candidate(provider=primary))
        # Fallbacks vêm de resolve_candidates quando disponível, inclusive
        # quando resolve() não encontrou um provedor primário.
        resolver = getattr(self._registry, "resolve_candidates", None)
        if callable(resolver):
            try:
                extras = resolver(username, task=task) or []
            except Exception as exc:
                logger.debug("Falha ao listar candidatos de fallback: %s", exc)
                extras = []
            for extra in extras:
                result.append(_Candidate(provider=extra))
        return result

    def _resolve_candidates(self, username: str | None, task: str) -> list[_Candidate]:
        combined: list[_Candidate] = []
        with self._lock:
            combined.extend(self._primary_candidates)
        combined.extend(self._registry_candidates(username, task))
        with self._lock:
            combined.extend(self._fallback_candidates)
        deduped: list[_Candidate] = []
        seen: set[tuple[str, str, str]] = set()
        for candidate in combined:
            if not self._supports_task(candidate, task):
                continue
            identity = self._identity(candidate)
            if identity in seen:
                continue
            seen.add(identity)
            deduped.append(candidate)
        return deduped

    # ------------------------------------------------------------------
    # Circuit breaker, health check e concorrência
    # ------------------------------------------------------------------
    def _breaker_for(self, key: str) -> CircuitBreaker:
        with self._lock:
            breaker = self._breakers.get(key)
            if breaker is None:
                breaker = CircuitBreaker(
                    name=key,
                    failure_threshold=self._failure_threshold,
                    recovery_timeout=self._recovery_timeout,
                    clock=self._clock,
                )
                self._breakers[key] = breaker
            return breaker

    def _limiter_for(self, key: str, provider: Any) -> ConcurrencyLimiter:
        config = getattr(provider, "config", None)
        limit = getattr(config, "max_concurrency", None) if config is not None else None
        limit = max(1, int(limit or self._max_concurrency))
        with self._lock:
            limiter = self._limiters.get(key)
            if limiter is None or limiter.max_concurrency != limit:
                limiter = ConcurrencyLimiter(limit)
                self._limiters[key] = limiter
            return limiter

    def check_health(self, provider: Any, *, force: bool = False,
                     alias: str | None = None) -> bool:
        candidate = _Candidate(provider=provider, alias=alias)
        if not self._health_check_enabled:
            return True
        checker = getattr(provider, "health_check", None)
        if not callable(checker):
            return True
        key = self._provider_key(candidate)
        now = self._clock()
        if not force:
            with self._lock:
                cached = self._health_cache.get(key)
            if cached is not None:
                checked_at, healthy = cached
                if self._health_check_ttl > 0 and now - checked_at < self._health_check_ttl:
                    return healthy
        try:
            healthy = bool(checker())
        except Exception as exc:
            logger.debug("Health check falhou para %s: %s", key, exc)
            healthy = False
        with self._lock:
            self._health_cache[key] = (now, healthy)
        self._metrics.record_health(healthy)
        if not healthy:
            logger.warning("Provedor %s reportou health_check=False", key)
        return healthy

    def _timeout_for(self, provider: Any) -> float | None:
        if self._timeout is not None:
            return self._timeout if self._timeout > 0 else None
        config = getattr(provider, "config", None)
        value = getattr(config, "timeout", None) if config is not None else None
        try:
            parsed = float(value) if value is not None else 0.0
        except (TypeError, ValueError):
            parsed = 0.0
        return parsed if parsed > 0 else None

    def _call_with_timeout(self, provider: Any, call: Callable[[], Any]) -> Any:
        timeout = self._timeout_for(provider)
        if timeout is None:
            return call()
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ryo-ai")
        future = pool.submit(call)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError as exc:
            future.cancel()
            raise AIProviderError(
                f"Timeout de {timeout:.2f}s excedido no provedor "
                f"{type(provider).__name__}."
            ) from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _provider_cost(self, provider: Any, response: AIResponse) -> float:
        config = getattr(provider, "config", None)
        input_price = float(getattr(config, "input_cost_per_1m", 0.0) or 0.0) if config else 0.0
        output_price = float(getattr(config, "output_cost_per_1m", 0.0) or 0.0) if config else 0.0
        return estimate_cost(
            response.usage,
            input_cost_per_1m=input_price,
            output_cost_per_1m=output_price,
        )

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------
    @staticmethod
    def _serialize_messages(messages: Sequence[Any]) -> list[dict[str, str]]:
        serialized: list[dict[str, str]] = []
        for message in messages:
            if isinstance(message, Mapping):
                role = str(message.get("role", ""))
                content = str(message.get("content", ""))
            else:
                role = str(getattr(message, "role", ""))
                content = str(getattr(message, "content", ""))
            serialized.append({"role": role, "content": content})
        return serialized

    def _cache_key(
        self,
        operation: str,
        *,
        task: str,
        username: str | None,
        system_prompt: str | None,
        temperature: float,
        max_tokens: int | None,
        payload: Any,
    ) -> str:
        return ResponseCache.make_key({
            "operation": operation,
            "task": task,
            "username": username,
            "system_prompt": system_prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "payload": payload,
        })

    def _cache_lookup(self, key: str) -> AIResponse | None:
        cached = self._cache.get(key)
        if cached is None:
            self._metrics.record_cache(False)
            return None
        self._metrics.record_cache(True)
        if isinstance(cached, AIResponse):
            return _clone_response(cached)
        return None

    def _cache_store(self, key: str, response: AIResponse) -> None:
        self._cache.set(key, _clone_response(response))

    def clear_cache(self) -> None:
        self._cache.clear()

    # ------------------------------------------------------------------
    # Execução com retry/fallback
    # ------------------------------------------------------------------
    def _format_error(self, exc: BaseException) -> str:
        return str(exc) or type(exc).__name__

    def _run_with_fallback(
        self,
        *,
        username: str | None,
        task: str,
        call: Callable[[Any], AIResponse],
    ) -> AIResponse:
        candidates = self._resolve_candidates(username, task)
        if not candidates:
            raise AIProviderNotFoundError(
                f"Nenhum provedor de IA disponível para a tarefa {task!r}."
            )

        last_error: BaseException | None = None
        processed_any = False
        attempts = max(1, int(self._retry_policy.max_attempts))

        for candidate in candidates:
            provider = candidate.provider
            key = self._provider_key(candidate)
            name = self._provider_name(candidate)

            if not self.check_health(provider, alias=candidate.alias):
                last_error = AIProviderError(
                    f"Provedor {name} indisponível (health check falhou)."
                )
                processed_any = True
                continue

            breaker = self._breaker_for(key)
            if not breaker.allow_request():
                self._metrics.record_circuit_skipped()
                last_error = AIProviderError(
                    f"Circuit breaker aberto para {key}; provedor ignorado."
                )
                logger.warning("Circuit breaker aberto para %s; usando fallback", key)
                processed_any = True
                continue

            if processed_any:
                self._metrics.record_fallback()
            processed_any = True
            limiter = self._limiter_for(key, provider)

            for attempt in range(attempts):
                self._metrics.record_request(name, task)
                started = time.perf_counter()
                try:
                    with limiter.acquire(timeout=self._concurrency_timeout):
                        response = self._call_with_timeout(
                            provider, lambda: call(provider)
                        )
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    if not isinstance(response, AIResponse):
                        raise AIProviderError(
                            f"Provedor {name} retornou resposta inválida "
                            f"({type(response).__name__})."
                        )
                    cost = self._provider_cost(provider, response)
                    self._metrics.record_success(
                        name,
                        latency_ms=latency_ms,
                        usage=response.usage,
                        cost_usd=cost,
                    )
                    breaker.record_success()
                    self._last_provider = provider
                    return response
                except Exception as exc:
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    self._metrics.record_failure(name, latency_ms=latency_ms)
                    last_error = exc
                    if attempt < attempts - 1:
                        delay = self._retry_policy.delay(attempt, rng=self._rng)
                        self._metrics.record_retry()
                        logger.warning(
                            "Falha em %s (tentativa %d/%d): %s; retry em %.3fs",
                            name,
                            attempt + 1,
                            attempts,
                            self._format_error(exc),
                            delay,
                        )
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    was_open = breaker.state == CircuitState.OPEN
                    breaker.record_failure()
                    if not was_open and breaker.state == CircuitState.OPEN:
                        self._metrics.record_circuit_open()
                    logger.warning(
                        "Provedor %s esgotou tentativas (%d): %s",
                        name,
                        attempts,
                        self._format_error(exc),
                    )
                    break

        if last_error is None:
            raise AIProviderNotFoundError(
                f"Nenhum provedor de IA disponível para a tarefa {task!r}."
            )
        raise AIProviderError(
            f"Todos os provedores falharam para a tarefa {task!r}: "
            f"{self._format_error(last_error)}"
        ) from last_error

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def chat(
        self,
        messages: Sequence[ChatMessage | Mapping[str, Any]],
        username: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.4,
        max_tokens: int | None = None,
        *,
        task: str = "chat",
        use_cache: bool | None = None,
    ) -> AIResponse:
        cache_enabled = self._cache.enabled and use_cache is not False
        cache_key = None
        if cache_enabled:
            cache_key = self._cache_key(
                "chat",
                task=task,
                username=username,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=max_tokens,
                payload=self._serialize_messages(messages),
            )
            cached = self._cache_lookup(cache_key)
            if cached is not None:
                return cached

        def call(provider: Any) -> AIResponse:
            kwargs: dict[str, Any] = {
                "system_prompt": system_prompt,
                "temperature": temperature,
            }
            if max_tokens is not None:
                kwargs["max_tokens"] = max_tokens
            return provider.chat(messages, **kwargs)

        response = self._run_with_fallback(
            username=username, task=task, call=call
        )
        if cache_enabled and cache_key is not None:
            self._cache_store(cache_key, response)
        return response

    def complete(
        self,
        prompt: str,
        username: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.4,
        *,
        task: str = "complete",
        use_cache: bool | None = None,
    ) -> AIResponse:
        cache_enabled = self._cache.enabled and use_cache is not False
        cache_key = None
        if cache_enabled:
            cache_key = self._cache_key(
                "complete",
                task=task,
                username=username,
                system_prompt=system_prompt,
                temperature=temperature,
                max_tokens=None,
                payload={"prompt": prompt},
            )
            cached = self._cache_lookup(cache_key)
            if cached is not None:
                return cached

        def call(provider: Any) -> AIResponse:
            complete = getattr(provider, "complete", None)
            if callable(complete):
                return complete(
                    prompt,
                    system_prompt=system_prompt,
                    temperature=temperature,
                )
            return provider.chat(
                [ChatMessage(role="user", content=prompt)],
                system_prompt=system_prompt,
                temperature=temperature,
            )

        response = self._run_with_fallback(
            username=username, task=task, call=call
        )
        if cache_enabled and cache_key is not None:
            self._cache_store(cache_key, response)
        return response

    def stream_chat(
        self,
        messages: Sequence[ChatMessage | Mapping[str, Any]],
        username: str | None = None,
        system_prompt: str | None = None,
        temperature: float = 0.4,
        max_tokens: int | None = None,
        *,
        task: str = "chat",
    ):
        candidates = self._resolve_candidates(username, task)
        if not candidates:
            raise AIProviderNotFoundError(
                f"Nenhum provedor de IA disponível para a tarefa {task!r}."
            )
        attempts = max(1, int(self._retry_policy.max_attempts))
        last_error: BaseException | None = None
        processed_any = False

        for candidate in candidates:
            provider = candidate.provider
            key = self._provider_key(candidate)
            name = self._provider_name(candidate)

            if not self.check_health(provider, alias=candidate.alias):
                last_error = AIProviderError(
                    f"Provedor {name} indisponível (health check falhou)."
                )
                processed_any = True
                continue

            breaker = self._breaker_for(key)
            if not breaker.allow_request():
                self._metrics.record_circuit_skipped()
                last_error = AIProviderError(
                    f"Circuit breaker aberto para {key}; provedor ignorado."
                )
                processed_any = True
                continue

            if processed_any:
                self._metrics.record_fallback()
            processed_any = True
            limiter = self._limiter_for(key, provider)

            for attempt in range(attempts):
                self._metrics.record_request(name, task)
                started = time.perf_counter()
                yielded = False
                success_recorded = False
                try:
                    with limiter.acquire(timeout=self._concurrency_timeout):
                        kwargs: dict[str, Any] = {
                            "system_prompt": system_prompt,
                            "temperature": temperature,
                        }
                        if max_tokens is not None:
                            kwargs["max_tokens"] = max_tokens
                        iterator = provider.stream_chat(messages, **kwargs)
                        for chunk in iterator:
                            if not success_recorded:
                                success_recorded = True
                                latency_ms = (time.perf_counter() - started) * 1000.0
                                self._metrics.record_success(
                                    name,
                                    latency_ms=latency_ms,
                                    usage=None,
                                    cost_usd=0.0,
                                )
                                breaker.record_success()
                                self._last_provider = provider
                            yielded = True
                            yield chunk
                    if not success_recorded:
                        latency_ms = (time.perf_counter() - started) * 1000.0
                        self._metrics.record_success(
                            name,
                            latency_ms=latency_ms,
                            usage=None,
                            cost_usd=0.0,
                        )
                        breaker.record_success()
                        self._last_provider = provider
                    return
                except Exception as exc:
                    latency_ms = (time.perf_counter() - started) * 1000.0
                    # Registra a falha mesmo após o primeiro chunk: o stream
                    # foi interrompido e precisa aparecer nas métricas.
                    self._metrics.record_failure(name, latency_ms=latency_ms)
                    last_error = exc
                    if yielded:
                        # Depois de emitir conteúdo não é seguro repetir/fallback
                        # (duplicaria tokens já entregues ao cliente).
                        breaker.record_failure()
                        if isinstance(exc, AIProviderError):
                            raise
                        raise AIProviderError(
                            f"Erro no streaming de {name}: {self._format_error(exc)}"
                        ) from exc
                    if attempt < attempts - 1:
                        delay = self._retry_policy.delay(attempt, rng=self._rng)
                        self._metrics.record_retry()
                        if delay > 0:
                            self._sleep(delay)
                        continue
                    was_open = breaker.state == CircuitState.OPEN
                    breaker.record_failure()
                    if not was_open and breaker.state == CircuitState.OPEN:
                        self._metrics.record_circuit_open()
                    break

        if last_error is None:
            raise AIProviderNotFoundError(
                f"Nenhum provedor de IA disponível para a tarefa {task!r}."
            )
        raise AIProviderError(
            f"Todos os provedores falharam no streaming para {task!r}: "
            f"{self._format_error(last_error)}"
        ) from last_error

    # ------------------------------------------------------------------
    # Observabilidade / manutenção
    # ------------------------------------------------------------------
    def reset_circuits(self) -> None:
        with self._lock:
            breakers = list(self._breakers.values())
        for breaker in breakers:
            breaker.reset()

    def clear_health_cache(self) -> None:
        with self._lock:
            self._health_cache.clear()

    def get_health(self) -> dict[str, dict[str, Any]]:
        now = self._clock()
        with self._lock:
            items = dict(self._health_cache)
        return {
            key: {
                "healthy": healthy,
                "checked_at": checked_at,
                "age_seconds": round(max(0.0, now - checked_at), 3),
            }
            for key, (checked_at, healthy) in items.items()
        }

    def stats(self) -> dict[str, Any]:
        with self._lock:
            breakers = {key: breaker.snapshot() for key, breaker in self._breakers.items()}
            limiters = {key: limiter.snapshot() for key, limiter in self._limiters.items()}
        fallback_order: list[str] = []
        if self._registry is not None:
            for name in getattr(self._registry, "list_providers", lambda: [])():
                fallback_order.append(str(name))
        return {
            "metrics": self._metrics.snapshot(),
            "circuit_breakers": breakers,
            "health": self.get_health(),
            "cache": self._cache.snapshot(),
            "concurrency": limiters,
            "retry_policy": {
                "max_attempts": self._retry_policy.max_attempts,
                "base_delay": self._retry_policy.base_delay,
                "max_delay": self._retry_policy.max_delay,
                "jitter": self._retry_policy.jitter,
            },
            "providers": fallback_order,
        }
