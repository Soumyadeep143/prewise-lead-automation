"""Provider interface shared by the real model and the offline reference model."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True, status: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status = status


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0


def count_tokens(text: str) -> int:
    """Cheap token estimate (~4 chars/token) used for cost accounting.

    Deliberately approximate and labelled as such in the eval report: it is good
    enough to compare variants, not a substitute for the provider's own usage
    numbers, which the OpenAI provider reports when available.
    """
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


@runtime_checkable
class Provider(Protocol):
    name: str
    model: str

    def complete(self, system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 900) -> LLMResult:
        ...
