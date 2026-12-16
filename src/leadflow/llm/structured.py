"""Schema-validated structured output with repair.

The model's reply is data, not truth: it is parsed, validated against a Pydantic
schema, and on failure re-asked with the validation error attached. After the
attempt budget it raises, and the caller decides (the pipeline falls back to the
reference model and queues the failure).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Type, TypeVar

from pydantic import BaseModel, ValidationError

from .base import LLMResult, Provider

T = TypeVar("T", bound=BaseModel)


class StructuredOutputError(RuntimeError):
    def __init__(self, message: str, *, raw: str = "", attempts: int = 0) -> None:
        super().__init__(message)
        self.raw = raw
        self.attempts = attempts


@dataclass
class StructuredCall:
    value: BaseModel
    model: str
    prompt_version: str = ""
    attempts: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    repaired: bool = False
    raw: str = ""
    notes: list[str] = field(default_factory=list)


def extract_json(text: str) -> str:
    """Pull the first JSON object out of a reply that may carry prose or fences."""
    if not text:
        return ""
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.DOTALL)
    candidate = (fenced.group(1) if fenced else text).strip()
    if candidate.startswith("{") and candidate.endswith("}"):
        return candidate
    start = candidate.find("{")
    if start == -1:
        return candidate
    depth = 0
    in_string = False
    escape = False
    for i in range(start, len(candidate)):
        ch = candidate[i]
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return candidate[start : i + 1]
    return candidate[start:]


def structured_call(
    provider: Provider,
    system: str,
    user: str,
    model_cls: Type[T],
    *,
    prompt_version: str = "",
    max_attempts: int = 3,
    temperature: float = 0.0,
    max_tokens: int = 900,
) -> StructuredCall:
    current_user = user
    total_prompt = total_completion = 0
    latency = 0.0
    last_error: Exception | None = None
    raw = ""
    for attempt in range(1, max_attempts + 1):
        result: LLMResult = provider.complete(system, current_user, temperature=temperature, max_tokens=max_tokens)
        total_prompt += result.prompt_tokens
        total_completion += result.completion_tokens
        latency += result.latency_ms
        raw = result.text
        payload = extract_json(result.text)
        try:
            value = model_cls.model_validate_json(payload)
            return StructuredCall(
                value=value,
                model=result.model,
                prompt_version=prompt_version,
                attempts=attempt,
                prompt_tokens=total_prompt,
                completion_tokens=total_completion,
                latency_ms=latency,
                repaired=attempt > 1,
                raw=raw,
            )
        except (ValidationError, ValueError) as exc:
            last_error = exc
            current_user = (
                f"{user}\n\n<REPAIR>\nYour previous reply was rejected: {exc}\n"
                "Return ONLY a JSON object that satisfies the schema. No prose, no code fences.\n</REPAIR>"
            )
    raise StructuredOutputError(
        f"model output failed schema validation after {max_attempts} attempts: {last_error}",
        raw=raw,
        attempts=max_attempts,
    )
