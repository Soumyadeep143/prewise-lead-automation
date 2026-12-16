"""Runtime settings, budget bands and model prices.

Everything is environment driven so no secret or threshold lives in code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or value == "" else value


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _load_dotenv(path: str = ".env") -> None:
    """Minimal .env loader: KEY=VALUE lines, no interpolation, never overrides."""
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


# Budget bands a services business can act on. Thresholds are the *top* of each
# band in the lead's own currency. A lead with no stated budget is "unclear",
# never guessed.
BUDGET_BANDS: dict[str, list[tuple[float, str]]] = {
    "INR": [(50_000, "low"), (250_000, "mid"), (1_000_000, "high"), (float("inf"), "enterprise")],
    "USD": [(1_000, "low"), (5_000, "mid"), (25_000, "high"), (float("inf"), "enterprise")],
    "EUR": [(1_000, "low"), (5_000, "mid"), (25_000, "high"), (float("inf"), "enterprise")],
    "GBP": [(1_000, "low"), (5_000, "mid"), (25_000, "high"), (float("inf"), "enterprise")],
}
DEFAULT_CURRENCY = "INR"

# USD per 1M tokens (input, output). Used for the cost column in the eval report.
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "reference": (0.0, 0.0),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "llama-3.3-70b-versatile": (0.59, 0.79),
}


def band_for(amount: float | None, currency: str | None) -> str:
    if amount is None or amount <= 0:
        return "unclear"
    table = BUDGET_BANDS.get((currency or DEFAULT_CURRENCY).upper(), BUDGET_BANDS[DEFAULT_CURRENCY])
    for ceiling, name in table:
        if amount <= ceiling:
            return name
    return "enterprise"


@dataclass(frozen=True)
class Settings:
    db_path: str = "./data/leadflow.db"
    provider: str = "reference"
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    prompt_version: str = "v2"
    api_key: str = ""
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    structured_max_attempts: int = 3
    hot_confidence: float = 0.70
    review_confidence: float = 0.50
    max_automated_messages: int = 3
    delivery: str = "simulated"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "hello@example.com"
    webhook_secret: str = ""
    booking_link: str = "https://teams.microsoft.com/l/meetup-join/example"
    sales_owner: str = "sales@example.com"
    log_pii: bool = False
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, load_dotenv: bool = True) -> "Settings":
        if load_dotenv:
            _load_dotenv()
        return cls(
            db_path=_env("LEADFLOW_DB", "./data/leadflow.db"),
            provider=_env("LEADFLOW_PROVIDER", "reference").lower(),
            base_url=_env("LEADFLOW_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            model=_env("LEADFLOW_MODEL", "gpt-4o-mini"),
            prompt_version=_env("LEADFLOW_PROMPT_VERSION", "v2"),
            api_key=_env("OPENAI_API_KEY", ""),
            llm_timeout_s=_env_float("LEADFLOW_LLM_TIMEOUT", 30.0),
            llm_max_retries=_env_int("LEADFLOW_LLM_RETRIES", 2),
            hot_confidence=_env_float("LEADFLOW_HOT_CONFIDENCE", 0.70),
            review_confidence=_env_float("LEADFLOW_REVIEW_CONFIDENCE", 0.50),
            max_automated_messages=_env_int("LEADFLOW_MAX_AUTOMATED_MESSAGES", 3),
            delivery=_env("LEADFLOW_DELIVERY", "simulated").lower(),
            smtp_host=_env("SMTP_HOST", ""),
            smtp_port=_env_int("SMTP_PORT", 587),
            smtp_user=_env("SMTP_USER", ""),
            smtp_password=_env("SMTP_PASSWORD", ""),
            smtp_from=_env("SMTP_FROM", "hello@example.com"),
            webhook_secret=_env("LEADFLOW_WEBHOOK_SECRET", "dev-shared-secret"),
            booking_link=_env("LEADFLOW_BOOKING_LINK", "https://teams.microsoft.com/l/meetup-join/example"),
            sales_owner=_env("LEADFLOW_SALES_OWNER", "sales@example.com"),
            log_pii=_env("LEADFLOW_LOG_PII", "0") == "1",
        )
