from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Mapping


class AIProviderError(Exception):
    """Fallback interno para evitar import circular; o core usa core.exceptions."""


# Importa a exceção canônica quando disponível (sempre no pacote real).
try:  # pragma: no cover - caminho normal
    from core.exceptions import AIProviderError as _CoreAIProviderError

    AIProviderError = _CoreAIProviderError  # type: ignore[assignment,misc]
except Exception:  # pragma: no cover
    pass


class CircuitState(str, Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreaker:
    """Circuit breaker thread-safe por provedor/modelo."""

    def __init__(
        self,
        *,
        name: str = "",
        failure_threshold: int = 3,
        recovery_timeout: float = 30.0,
        half_open_max_calls: int = 1,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.name = name
        self.failure_threshold = max(1, int(failure_threshold))
        self.recovery_timeout = max(0.0, float(recovery_timeout))
        self.half_open_max_calls = max(1, int(half_open_max_calls))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at: float | None = None
        self._half_open_calls = 0
        self._success_count = 0

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._state

    @property
    def failure_count(self) -> int:
        with self._lock:
            return self._failure_count

    def allow_request(self) -> bool:
        with self._lock:
            now = self._clock()
            if self._state == CircuitState.OPEN:
                if (
                    self._opened_at is not None
                    and now - self._opened_at >= self.recovery_timeout
                ):
                    self._state = CircuitState.HALF_OPEN
                    self._half_open_calls = 0
                else:
                    return False
            if self._state == CircuitState.HALF_OPEN:
                if self._half_open_calls >= self.half_open_max_calls:
                    return False
                self._half_open_calls += 1
                return True
            return True

    def record_success(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._opened_at = None
            self._half_open_calls = 0
            self._success_count += 1

    def record_failure(self) -> None:
        with self._lock:
            self._failure_count += 1
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._half_open_calls = 0
                return
            if self._failure_count >= self.failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()

    def reset(self) -> None:
        with self._lock:
            self._state = CircuitState.CLOSED
            self._failure_count = 0
            self._opened_at = None
            self._half_open_calls = 0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            remaining = 0.0
            if self._state == CircuitState.OPEN and self._opened_at is not None:
                remaining = max(0.0, self.recovery_timeout - (now - self._opened_at))
            return {
                "name": self.name,
                "state": self._state.value,
                "failure_count": self._failure_count,
                "failure_threshold": self.failure_threshold,
                "recovery_timeout": self.recovery_timeout,
                "recovery_remaining": round(remaining, 3),
                "success_count": self._success_count,
            }


def compute_backoff(
    attempt: int,
    *,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    jitter: bool = True,
    rng: Callable[[], float] | None = None,
) -> float:
    """Backoff exponencial com jitter (full jitter por padrão).

    ``attempt`` é 0-based (primeira falha = 0). O resultado nunca excede
    ``max_delay`` e nunca é negativo.
    """
    base = max(0.0, float(base_delay))
    cap = max(0.0, float(max_delay))
    if cap == 0.0 or base == 0.0:
        return 0.0
    exponential = min(cap, base * (2 ** max(0, int(attempt))))
    if not jitter:
        return exponential
    random_value = (rng or random.random)()
    random_value = max(0.0, min(1.0, float(random_value)))
    return min(cap, exponential * random_value)


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 8.0
    jitter: bool = True

    def delay(self, attempt: int, rng: Callable[[], float] | None = None) -> float:
        return compute_backoff(
            attempt,
            base_delay=self.base_delay,
            max_delay=self.max_delay,
            jitter=self.jitter,
            rng=rng,
        )


class ConcurrencyLimiter:
    """Semáforo com timeout e contabilização de uso concorrente."""

    def __init__(self, max_concurrency: int = 8) -> None:
        self.max_concurrency = max(1, int(max_concurrency))
        self._semaphore = threading.BoundedSemaphore(self.max_concurrency)
        self._lock = threading.Lock()
        self._active = 0
        self._peak = 0
        self._rejected = 0

    @property
    def active(self) -> int:
        with self._lock:
            return self._active

    @property
    def peak(self) -> int:
        with self._lock:
            return self._peak

    @property
    def rejected(self) -> int:
        with self._lock:
            return self._rejected

    class _Lease:
        def __init__(
            self, limiter: "ConcurrencyLimiter", timeout: float | None = None
        ) -> None:
            self._limiter = limiter
            self._timeout = timeout
            self._acquired = False

        def __enter__(self) -> "ConcurrencyLimiter._Lease":
            if self._timeout is None:
                acquired = self._limiter._semaphore.acquire()
            else:
                acquired = self._limiter._semaphore.acquire(timeout=max(0.0, self._timeout))
            if not acquired:
                with self._limiter._lock:
                    self._limiter._rejected += 1
                raise AIProviderError(
                    f"Limite de concorrência atingido ({self._limiter.max_concurrency})."
                )
            self._acquired = True
            with self._limiter._lock:
                self._limiter._active += 1
                self._limiter._peak = max(
                    self._limiter._peak, self._limiter._active
                )
            return self

        def __exit__(self, *exc: Any) -> None:
            if self._acquired:
                self._acquired = False
                with self._limiter._lock:
                    self._limiter._active -= 1
                self._limiter._semaphore.release()

    def acquire(self, timeout: float | None = None) -> "ConcurrencyLimiter._Lease":
        return ConcurrencyLimiter._Lease(self, timeout=timeout)

    def run(self, fn: Callable[[], Any], *, timeout: float | None = None) -> Any:
        with self.acquire(timeout=timeout):
            return fn()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "max_concurrency": self.max_concurrency,
                "active": self._active,
                "peak": self._peak,
                "rejected": self._rejected,
            }


def extract_usage(usage: Mapping[str, Any] | None) -> dict[str, int]:
    if not usage:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    return {
        "prompt_tokens": max(0, prompt),
        "completion_tokens": max(0, completion),
        "total_tokens": max(0, total),
    }


def estimate_cost(
    usage: Mapping[str, Any] | None,
    *,
    input_cost_per_1m: float = 0.0,
    output_cost_per_1m: float = 0.0,
) -> float:
    parsed = extract_usage(usage)
    cost = (
        parsed["prompt_tokens"] * float(input_cost_per_1m)
        + parsed["completion_tokens"] * float(output_cost_per_1m)
    ) / 1_000_000.0
    return round(cost, 10)


class ProviderMetrics:
    """Métricas agregadas de requisições a provedores."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.requests = 0
        self.successes = 0
        self.failures = 0
        self.retries = 0
        self.fallbacks = 0
        self.circuit_open = 0
        self.circuit_skipped = 0
        self.health_checks = 0
        self.health_failures = 0
        self.cache_hits = 0
        self.cache_misses = 0
        self.total_latency_ms = 0.0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.cost_usd = 0.0
        self.by_provider: dict[str, dict[str, Any]] = {}
        self.by_task: dict[str, int] = {}

    def _provider_bucket(self, key: str) -> dict[str, Any]:
        bucket = self.by_provider.get(key)
        if bucket is None:
            bucket = {
                "requests": 0,
                "successes": 0,
                "failures": 0,
                "latency_ms": 0.0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
            }
            self.by_provider[key] = bucket
        return bucket

    def record_request(self, key: str, task: str) -> None:
        with self._lock:
            self.requests += 1
            self._provider_bucket(key)["requests"] += 1
            self.by_task[task] = self.by_task.get(task, 0) + 1

    def record_success(
        self,
        key: str,
        *,
        latency_ms: float,
        usage: Mapping[str, Any] | None = None,
        cost_usd: float = 0.0,
    ) -> None:
        parsed = extract_usage(usage)
        with self._lock:
            self.successes += 1
            self.total_latency_ms += max(0.0, latency_ms)
            self.prompt_tokens += parsed["prompt_tokens"]
            self.completion_tokens += parsed["completion_tokens"]
            self.total_tokens += parsed["total_tokens"]
            self.cost_usd = round(self.cost_usd + float(cost_usd), 10)
            bucket = self._provider_bucket(key)
            bucket["successes"] += 1
            bucket["latency_ms"] += max(0.0, latency_ms)
            bucket["prompt_tokens"] += parsed["prompt_tokens"]
            bucket["completion_tokens"] += parsed["completion_tokens"]
            bucket["total_tokens"] += parsed["total_tokens"]
            bucket["cost_usd"] = round(bucket["cost_usd"] + float(cost_usd), 10)

    def record_failure(self, key: str, *, latency_ms: float = 0.0) -> None:
        with self._lock:
            self.failures += 1
            self.total_latency_ms += max(0.0, latency_ms)
            bucket = self._provider_bucket(key)
            bucket["failures"] += 1
            bucket["latency_ms"] += max(0.0, latency_ms)

    def record_retry(self) -> None:
        with self._lock:
            self.retries += 1

    def record_fallback(self) -> None:
        with self._lock:
            self.fallbacks += 1

    def record_circuit_open(self) -> None:
        with self._lock:
            self.circuit_open += 1

    def record_circuit_skipped(self) -> None:
        with self._lock:
            self.circuit_skipped += 1

    def record_health(self, ok: bool) -> None:
        with self._lock:
            self.health_checks += 1
            if not ok:
                self.health_failures += 1

    def record_cache(self, hit: bool) -> None:
        with self._lock:
            if hit:
                self.cache_hits += 1
            else:
                self.cache_misses += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            successful = self.successes
            average_latency = (
                self.total_latency_ms / (self.successes + self.failures)
                if (self.successes + self.failures)
                else 0.0
            )
            by_provider: dict[str, dict[str, Any]] = {}
            for key, bucket in self.by_provider.items():
                item = dict(bucket)
                count = bucket["successes"] + bucket["failures"]
                item["avg_latency_ms"] = round(
                    bucket["latency_ms"] / count if count else 0.0, 3
                )
                item["latency_ms"] = round(bucket["latency_ms"], 3)
                by_provider[key] = item
            return {
                "requests": self.requests,
                "successes": successful,
                "failures": self.failures,
                "retries": self.retries,
                "fallbacks": self.fallbacks,
                "circuit_open": self.circuit_open,
                "circuit_skipped": self.circuit_skipped,
                "health_checks": self.health_checks,
                "health_failures": self.health_failures,
                "cache_hits": self.cache_hits,
                "cache_misses": self.cache_misses,
                "total_latency_ms": round(self.total_latency_ms, 3),
                "avg_latency_ms": round(average_latency, 3),
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens,
                "cost_usd": round(self.cost_usd, 10),
                "by_provider": by_provider,
                "by_task": dict(self.by_task),
            }


class ResponseCache:
    """Cache LRU com TTL, thread-safe."""

    def __init__(
        self,
        *,
        max_entries: int = 128,
        ttl_seconds: float = 300.0,
        enabled: bool = True,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.enabled = bool(enabled)
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._hits = 0
        self._misses = 0

    @staticmethod
    def make_key(payload: Mapping[str, Any]) -> str:
        serialized = json.dumps(
            payload, sort_keys=True, default=str, ensure_ascii=False
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        if not self.enabled:
            return None
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            expires_at, value = entry
            if self.ttl_seconds and self._clock() >= expires_at:
                self._entries.pop(key, None)
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return value

    def set(self, key: str, value: Any) -> None:
        if not self.enabled:
            return
        with self._lock:
            expires_at = self._clock() + self.ttl_seconds if self.ttl_seconds else float("inf")
            self._entries[key] = (expires_at, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self.enabled,
                "entries": len(self._entries),
                "max_entries": self.max_entries,
                "ttl_seconds": self.ttl_seconds,
                "hits": self._hits,
                "misses": self._misses,
            }


__all__ = [
    "AIProviderError",
    "CircuitBreaker",
    "CircuitState",
    "ConcurrencyLimiter",
    "ProviderMetrics",
    "ResponseCache",
    "RetryPolicy",
    "compute_backoff",
    "estimate_cost",
    "extract_usage",
]
