"""Cost and latency accounting."""

from __future__ import annotations

from .config import MODEL_PRICES


def cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    price_in, price_out = MODEL_PRICES.get(model, (0.0, 0.0))
    return round(prompt_tokens / 1_000_000 * price_in + completion_tokens / 1_000_000 * price_out, 8)


def price_known(model: str) -> bool:
    return model in MODEL_PRICES
