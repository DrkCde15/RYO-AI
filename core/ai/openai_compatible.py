from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

from core.ai.provider import AIResponse, BaseProvider, ChatMessage, ProviderConfig
from core.ai.resilience import ConcurrencyLimiter, compute_backoff
from core.exceptions import AIProviderError

logger = logging.getLogger(__name__)


def _build_headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def _build_payload(messages: list[ChatMessage], model: str,
                   system_prompt: str | None = None,
                   temperature: float = 0.4,
                   max_tokens: int | None = None) -> dict[str, Any]:
    msgs = []
    if system_prompt:
        msgs.append({"role": "system", "content": system_prompt})
    msgs.extend({"role": m.role, "content": m.content} for m in messages)
    payload: dict[str, Any] = {
        "model": model,
        "messages": msgs,
        "temperature": temperature,
    }
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    return payload


class OpenAICompatibleProvider(BaseProvider):
    def __init__(self, config: ProviderConfig, api_key: str, model_name: str = "") -> None:
        super().__init__(config, api_key, model_name)
        self._rate_limit_window: list[float] = []
        self._rate_limit_lock = __import__("threading").Lock()
        self._concurrency = ConcurrencyLimiter(
            getattr(config, "max_concurrency", 8) or 8
        )

    @property
    def concurrency(self) -> ConcurrencyLimiter:
        return self._concurrency

    def _check_rate_limit(self) -> None:
        with self._rate_limit_lock:
            now = time.monotonic()
            window_start = now - 60.0
            self._rate_limit_window = [
                t for t in self._rate_limit_window if t > window_start
            ]
            if len(self._rate_limit_window) >= self.config.rate_limit_rpm:
                sleep_time = self._rate_limit_window[0] - window_start
                if sleep_time > 0:
                    logger.warning(
                        "Rate limit reached for %s, sleeping %.1fs",
                        self.config.name,
                        sleep_time,
                    )
                    time.sleep(sleep_time)
                    self._rate_limit_window = [
                        t
                        for t in self._rate_limit_window
                        if t > time.monotonic() - 60.0
                    ]
            self._rate_limit_window.append(now)

    def _retry_after_seconds(self, response: Any, attempt: int) -> float:
        """Calcula espera para 429 com jitter e Retry-After limitado."""
        max_delay = max(
            0.0,
            float(
                getattr(self.config, "retry_max_delay", 8.0)
                or 8.0
            ),
        )
        raw = None
        try:
            raw = response.headers.get("Retry-After")
        except Exception:
            raw = None
        if raw is not None:
            try:
                parsed = float(str(raw).strip())
            except (TypeError, ValueError):
                parsed = None
            if parsed is not None:
                return min(max_delay, max(0.0, parsed))
        return compute_backoff(
            attempt,
            base_delay=getattr(self.config, "retry_base_delay", 0.5) or 0.5,
            max_delay=max_delay,
            jitter=True,
        )

    def _backoff(self, attempt: int) -> float:
        return compute_backoff(
            attempt,
            base_delay=getattr(self.config, "retry_base_delay", 0.5) or 0.5,
            max_delay=getattr(self.config, "retry_max_delay", 8.0) or 8.0,
            jitter=True,
        )

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = _build_headers(self.api_key)
        last_error: Exception | None = None
        max_attempts = max(1, int(self.config.max_retries))

        for attempt in range(max_attempts):
            is_last = attempt == max_attempts - 1
            try:
                with self._concurrency.acquire(timeout=self.config.timeout):
                    self._check_rate_limit()
                    response = requests.post(
                        url,
                        headers=headers,
                        json=payload,
                        timeout=self.config.timeout,
                    )

                status = int(getattr(response, "status_code", 200) or 200)
                if status == 429:
                    last_error = AIProviderError(
                        f"Rate limit (429) from {self.config.name}"
                    )
                    if is_last:
                        raise last_error
                    delay = self._retry_after_seconds(response, attempt)
                    logger.warning(
                        "429 on %s, retry %d/%d after %.2fs",
                        self.config.name,
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    time.sleep(delay)
                    continue

                if status >= 500:
                    last_error = AIProviderError(
                        f"HTTP {status} from {self.config.name}"
                    )
                    if is_last:
                        raise last_error
                    delay = self._backoff(attempt)
                    logger.warning(
                        "HTTP %d on %s, retry %d/%d after %.2fs",
                        status,
                        self.config.name,
                        attempt + 1,
                        max_attempts,
                        delay,
                    )
                    time.sleep(delay)
                    continue

                response.raise_for_status()
                return response.json()

            except AIProviderError:
                raise
            except requests.Timeout as exc:
                last_error = exc
                logger.warning(
                    "Timeout on %s (attempt %d/%d)",
                    self.config.name,
                    attempt + 1,
                    max_attempts,
                )
                if is_last:
                    raise AIProviderError(str(exc)) from exc
                time.sleep(self._backoff(attempt))
            except requests.RequestException as exc:
                last_error = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # Erros 4xx (exceto 429, já tratado) não devem ser repetidos.
                if status is not None and 400 <= int(status) < 500:
                    raise AIProviderError(str(exc)) from exc
                logger.error(
                    "Request error on %s (attempt %d/%d): %s",
                    self.config.name,
                    attempt + 1,
                    max_attempts,
                    exc,
                )
                if is_last:
                    raise AIProviderError(str(exc)) from exc
                time.sleep(self._backoff(attempt))

        raise AIProviderError(
            f"All {max_attempts} retries exhausted for {self.config.name}"
        ) from last_error

    def chat(self, messages: list[ChatMessage], system_prompt: str | None = None,
             temperature: float = 0.4, max_tokens: int | None = None) -> AIResponse:
        payload = _build_payload(messages, self.model_name, system_prompt, temperature, max_tokens)
        data = self._request(payload)
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        usage = data.get("usage")
        return AIResponse(
            content=content,
            provider=self.config.name,
            model=self.model_name,
            usage=usage,
            raw=data,
        )

    def stream_chat(self, messages: list[ChatMessage], system_prompt: str | None = None,
                    temperature: float = 0.4, max_tokens: int | None = None):
        """Consome ``stream=True`` do provedor OpenAI-compatível e emite deltas."""
        payload = _build_payload(messages, self.model_name, system_prompt, temperature, max_tokens)
        payload["stream"] = True
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = _build_headers(self.api_key)
        last_error: Exception | None = None
        max_attempts = max(1, int(self.config.max_retries))

        for attempt in range(max_attempts):
            is_last = attempt == max_attempts - 1
            yielded = False
            try:
                with self._concurrency.acquire(timeout=self.config.timeout):
                    self._check_rate_limit()
                    with requests.post(
                        url,
                        headers=headers,
                        json=payload,
                        timeout=self.config.timeout,
                        stream=True,
                    ) as response:
                        status = int(getattr(response, "status_code", 200) or 200)
                        if status == 429:
                            last_error = AIProviderError(
                                f"Rate limit (429) from {self.config.name}"
                            )
                            if is_last:
                                raise last_error
                            delay = self._retry_after_seconds(response, attempt)
                            logger.warning(
                                "429 on %s (stream), retry %d/%d after %.2fs",
                                self.config.name,
                                attempt + 1,
                                max_attempts,
                                delay,
                            )
                            time.sleep(delay)
                            continue

                        response.raise_for_status()

                        for raw_line in response.iter_lines(decode_unicode=False):
                            if not raw_line:
                                continue
                            if isinstance(raw_line, bytes):
                                line = raw_line.decode("utf-8", errors="ignore").strip()
                            else:
                                line = str(raw_line).strip()
                            if not line.startswith("data:"):
                                continue
                            data = line[len("data:"):].strip()
                            if data == "[DONE]":
                                return
                            try:
                                chunk = json.loads(data)
                            except json.JSONDecodeError:
                                continue
                            choices = chunk.get("choices") or []
                            if not choices:
                                continue
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content")
                            if content:
                                yielded = True
                                yield content
                    return
            except AIProviderError:
                raise
            except requests.RequestException as exc:
                last_error = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status is not None and 400 <= int(status) < 500:
                    raise AIProviderError(str(exc)) from exc
                logger.warning(
                    "Stream error on %s (attempt %d/%d): %s",
                    self.config.name,
                    attempt + 1,
                    max_attempts,
                    exc,
                )
                if yielded or is_last:
                    raise AIProviderError(str(exc)) from exc
                time.sleep(self._backoff(attempt))

        raise AIProviderError(
            f"All {max_attempts} retries exhausted for {self.config.name}"
        ) from last_error

    def complete(self, prompt: str, system_prompt: str | None = None,
                 temperature: float = 0.4) -> AIResponse:
        return self.chat(
            messages=[ChatMessage(role="user", content=prompt)],
            system_prompt=system_prompt,
            temperature=temperature,
        )

    def health_check(self) -> bool:
        try:
            url = f"{self.config.base_url.rstrip('/')}/models"
            headers = _build_headers(self.api_key)
            resp = requests.get(url, headers=headers, timeout=self.config.timeout)
            return bool(resp.ok)
        except Exception:
            return False
