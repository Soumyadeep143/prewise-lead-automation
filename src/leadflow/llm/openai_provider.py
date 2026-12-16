"""OpenAI-compatible chat-completions provider.

Works with any endpoint that speaks /chat/completions (OpenAI, Groq, Together, a
local vLLM or Ollama gateway): set LEADFLOW_BASE_URL, LEADFLOW_MODEL and the key.
Retries cover timeouts, 429 and 5xx with exponential backoff; any other 4xx is
treated as permanent so the pipeline falls back instead of hammering.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request

from .base import LLMResult, ProviderError, count_tokens


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 30.0,
        max_retries: int = 2,
        backoff_s: float = 0.5,
    ) -> None:
        if not api_key:
            raise ProviderError("OPENAI_API_KEY is not set", retryable=False)
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_s = backoff_s

    def complete(self, system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 900) -> LLMResult:
        body = json.dumps(
            {
                "model": self.model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            }
        ).encode()
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            started = time.perf_counter()
            request = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=body,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                    payload = json.loads(response.read().decode())
                content = payload["choices"][0]["message"]["content"] or ""
                usage = payload.get("usage") or {}
                return LLMResult(
                    text=content,
                    model=payload.get("model", self.model),
                    prompt_tokens=int(usage.get("prompt_tokens") or count_tokens(system) + count_tokens(user)),
                    completion_tokens=int(usage.get("completion_tokens") or count_tokens(content)),
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
            except urllib.error.HTTPError as exc:  # pragma: no cover - network path
                detail = exc.read().decode(errors="replace")[:400]
                retryable = exc.code == 429 or exc.code >= 500
                last_error = ProviderError(f"HTTP {exc.code}: {detail}", retryable=retryable, status=exc.code)
                if not retryable:
                    raise last_error from exc
            except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:  # pragma: no cover
                last_error = ProviderError(f"network error: {exc}", retryable=True)
            if attempt < self.max_retries:
                time.sleep(self.backoff_s * (2**attempt))
        raise last_error or ProviderError("provider failed with no error recorded")
