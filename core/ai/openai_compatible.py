from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

from core.ai.provider import AIResponse, BaseProvider, ChatMessage, ProviderConfig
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

    def _check_rate_limit(self) -> None:
        now = time.monotonic()
        window_start = now - 60.0
        self._rate_limit_window = [t for t in self._rate_limit_window if t > window_start]
        if len(self._rate_limit_window) >= self.config.rate_limit_rpm:
            sleep_time = self._rate_limit_window[0] - window_start
            if sleep_time > 0:
                logger.warning("Rate limit reached for %s, sleeping %.1fs", self.config.name, sleep_time)
                time.sleep(sleep_time)
                self._rate_limit_window = [t for t in self._rate_limit_window if t > time.monotonic() - 60.0]
        self._rate_limit_window.append(now)

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = _build_headers(self.api_key)
        last_error: Exception | None = None

        for attempt in range(self.config.max_retries):
            try:
                self._check_rate_limit()
                response = requests.post(url, headers=headers, json=payload, timeout=self.config.timeout)

                if response.status_code == 429:
                    retry_after = int(response.headers.get("Retry-After", 2 ** attempt))
                    logger.warning("429 on %s, retry %d/%d after %ds", self.config.name, attempt + 1, self.config.max_retries, retry_after)
                    time.sleep(retry_after)
                    continue

                response.raise_for_status()
                return response.json()

            except requests.Timeout as e:
                last_error = e
                logger.warning("Timeout on %s (attempt %d/%d)", self.config.name, attempt + 1, self.config.max_retries)
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** attempt)

            except requests.RequestException as e:
                last_error = e
                logger.error("Request error on %s (attempt %d/%d): %s", self.config.name, attempt + 1, self.config.max_retries, e)
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** attempt)
                else:
                    raise AIProviderError(str(e)) from e

        raise AIProviderError(f"All {self.config.max_retries} retries exhausted for {self.config.name}") from last_error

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

        for attempt in range(self.config.max_retries):
            yielded = False
            try:
                self._check_rate_limit()
                with requests.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.config.timeout,
                    stream=True,
                ) as response:
                    if response.status_code == 429:
                        retry_after = int(response.headers.get("Retry-After", 2 ** attempt))
                        logger.warning(
                            "429 on %s (stream), retry %d/%d after %ds",
                            self.config.name, attempt + 1, self.config.max_retries, retry_after,
                        )
                        time.sleep(retry_after)
                        continue

                    response.raise_for_status()

                    for raw_line in response.iter_lines(decode_unicode=False):
                        if not raw_line:
                            continue
                        line = raw_line.decode("utf-8", errors="ignore").strip()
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
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(
                    "Stream error on %s (attempt %d/%d): %s",
                    self.config.name, attempt + 1, self.config.max_retries, exc,
                )
                if yielded or attempt == self.config.max_retries - 1:
                    raise AIProviderError(str(exc)) from exc
                time.sleep(2 ** attempt)

        raise AIProviderError(f"All {self.config.max_retries} retries exhausted for {self.config.name}") from last_error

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
            return resp.ok
        except Exception:
            return False
