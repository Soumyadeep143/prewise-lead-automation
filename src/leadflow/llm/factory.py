"""Provider selection. One env var swaps the model; no pipeline code changes."""

from __future__ import annotations

from ..config import Settings
from .base import Provider
from .openai_provider import OpenAIProvider
from .reference import ReferenceProvider


def build_provider(settings: Settings) -> Provider:
    if settings.provider in ("reference", "offline", "rules"):
        return ReferenceProvider()
    if settings.provider in ("openai", "compatible", "groq"):
        return OpenAIProvider(
            api_key=settings.api_key,
            model=settings.model,
            base_url=settings.base_url,
            timeout_s=settings.llm_timeout_s,
            max_retries=settings.llm_max_retries,
        )
    raise ValueError(f"unknown LEADFLOW_PROVIDER {settings.provider!r}")
