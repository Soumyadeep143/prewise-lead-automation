"""Schemas. The LLM's output is validated against these, never trusted as text."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Source(str, Enum):
    INSTAGRAM = "instagram"
    WEBSITE = "website"


class LeadStatus(str, Enum):
    NEW = "new"
    QUALIFYING = "qualifying"
    NEEDS_INFO = "needs_info"
    SCORED = "scored"
    BOOKING_SENT = "booking_sent"
    FOLLOWUP_SENT = "followup_sent"
    NURTURE = "nurture"
    HANDED_OVER = "handed_over"
    CLOSED = "closed"
    OPTED_OUT = "opted_out"


Score = Literal["Hot", "Warm", "Cold"]
Action = Literal["book", "followup", "nurture", "handover"]
BudgetBand = Literal["low", "mid", "high", "enterprise", "unclear"]
Timeline = Literal["now", "this_quarter", "later", "unknown"]


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    instagram_handle: str | None = None
    company: str | None = None
    location: str | None = None

    @field_validator("email")
    @classmethod
    def _email_shape(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().lower()
        return v if "@" in v and "." in v.split("@")[-1] else None

    @field_validator("phone")
    @classmethod
    def _phone_shape(cls, v: str | None) -> str | None:
        if v is None:
            return None
        digits = "".join(ch for ch in v if ch.isdigit() or ch == "+")
        return digits or None


class NormalizedLead(BaseModel):
    """One lead event, whatever channel it arrived on."""

    model_config = ConfigDict(extra="forbid")

    lead_id: str | None = None
    source: Source
    source_event_id: str
    received_at: str = Field(default_factory=utcnow)
    contact: Contact = Field(default_factory=Contact)
    message_text: str = ""
    channel_meta: dict = Field(default_factory=dict)
    raw_payload: dict = Field(default_factory=dict)

    @property
    def has_contact(self) -> bool:
        c = self.contact
        return bool(c.email or c.phone or c.instagram_handle)


class Qualification(BaseModel):
    """Structured output of the Qualify agent. Validated, repaired, then stored."""

    model_config = ConfigDict(extra="forbid")

    need: str | None = None
    budget_amount: float | None = None
    currency: str | None = None
    budget_band: BudgetBand = "unclear"
    timeline: Timeline = "unknown"
    decision_maker: bool | None = None
    company: str | None = None
    location: str | None = None
    contact_email: str | None = None
    contact_phone: str | None = None
    clarifying_questions: list[str] = Field(default_factory=list)
    missing_critical: list[str] = Field(default_factory=list)
    field_confidence: dict[str, float] = Field(default_factory=dict)

    @field_validator("clarifying_questions")
    @classmethod
    def _max_two_questions(cls, v: list[str]) -> list[str]:
        return [q.strip() for q in v if q and q.strip()][:2]

    @field_validator("field_confidence")
    @classmethod
    def _clamp(cls, v: dict[str, float]) -> dict[str, float]:
        return {k: max(0.0, min(1.0, float(x))) for k, x in v.items()}


class Signal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    weight: float
    hit: bool
    evidence: str = ""


class Scoring(BaseModel):
    """Structured output of the Score agent."""

    model_config = ConfigDict(extra="forbid")

    score: Score
    reason: str
    confidence: float = 0.0
    signals: list[Signal] = Field(default_factory=list)

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return max(0.0, min(1.0, float(v)))

    @property
    def weighted_total(self) -> float:
        return round(sum(s.weight for s in self.signals if s.hit), 2)


class RouteDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Action
    template_id: str | None = None
    priority: Literal["normal", "high"] = "normal"
    reasons: list[str] = Field(default_factory=list)


class PipelineResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lead_id: str
    source: Source
    status: LeadStatus
    score: Score | None = None
    confidence: float | None = None
    action: Action | None = None
    duplicate: bool = False
    idempotent_replay: bool = False
    injection_flagged: bool = False
    sensitive_flags: list[str] = Field(default_factory=list)
    messages_sent: int = 0
    handover_id: str | None = None
    degraded: bool = False
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    prompt_version: str = ""
    model: str = ""
