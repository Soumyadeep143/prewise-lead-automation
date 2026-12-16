"""Routing: deterministic code, not a prompt.

The model decides how promising a lead looks; this module decides what happens
next. Keeping that split means a prompt change can move a score, but it cannot
by itself send a message to a stranger.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Settings
from ..models import LeadStatus, NormalizedLead, Qualification, RouteDecision, Scoring

SENSITIVE_REASON = {
    "legal_threat": "legal threat or legal notice",
    "complaint": "complaint or refund demand",
    "abuse": "abusive message",
    "asks_for_human": "asked for a human",
    "health_or_minor": "sensitive personal context (health or minor)",
}


@dataclass
class RoutingResult:
    decision: RouteDecision
    status: LeadStatus
    notes: list[str] = field(default_factory=list)


def route(
    settings: Settings,
    lead: NormalizedLead,
    qualification: Qualification,
    scoring: Scoring,
    sensitive_flags: list[str],
    injection_flagged: bool,
    messages_sent: int,
) -> RoutingResult:
    notes: list[str] = []
    if sensitive_flags:
        reasons = [SENSITIVE_REASON.get(f, f) for f in sensitive_flags]
        return RoutingResult(
            RouteDecision(action="handover", priority="high", reasons=[f"sensitive: {', '.join(reasons)}"]),
            LeadStatus.HANDED_OVER,
            notes=["sensitive case routed to a human before any automated message"],
        )

    if not lead.has_contact:
        return RoutingResult(
            RouteDecision(action="handover", priority="normal", reasons=["no usable contact channel"]),
            LeadStatus.HANDED_OVER,
            notes=["lead has no email, phone or handle"],
        )

    if injection_flagged:
        return RoutingResult(
            RouteDecision(
                action="handover",
                priority="high",
                reasons=["prompt-injection attempt in the lead message; score left unchanged, human confirms before contact"],
            ),
            LeadStatus.HANDED_OVER,
            notes=["injection flag routes to a human, never to an automated message"],
        )

    if scoring.confidence < settings.review_confidence and scoring.score != "Cold":
        return RoutingResult(
            RouteDecision(
                action="handover",
                priority="normal",
                reasons=[f"confidence {scoring.confidence:.2f} below review threshold {settings.review_confidence:.2f}"],
            ),
            LeadStatus.HANDED_OVER,
            notes=["low confidence: a human reads it rather than the automation guessing"],
        )

    if scoring.confidence < settings.review_confidence:
        # A low-confidence Cold is parked, not reviewed: being wrong costs a
        # missed nurture, not a message to a stranger. A low-confidence Warm or
        # Hot is a person's call, because the next step is contact.
        return RoutingResult(
            RouteDecision(action="nurture", template_id="nurture",
                          reasons=[f"Cold at confidence {scoring.confidence:.2f}; parked rather than reviewed"]),
            LeadStatus.NURTURE,
            notes=["low confidence Cold parked: no human attention spent, no automated claim made"],
        )

    if messages_sent >= settings.max_automated_messages:
        return RoutingResult(
            RouteDecision(
                action="handover",
                priority="normal",
                reasons=[f"automated message cap reached ({settings.max_automated_messages})"],
            ),
            LeadStatus.HANDED_OVER,
            notes=["message cap: no further automated contact"],
        )

    if scoring.score == "Hot" and scoring.confidence >= settings.hot_confidence:
        return RoutingResult(
            RouteDecision(action="book", template_id="booking_invite", reasons=[f"Hot at confidence {scoring.confidence:.2f}"]),
            LeadStatus.BOOKING_SENT,
        )
    if scoring.score == "Hot":
        notes.append("Hot but confidence under the booking threshold: a human confirms first")
        return RoutingResult(
            RouteDecision(
                action="handover",
                priority="high",
                reasons=[f"Hot at confidence {scoring.confidence:.2f}, below booking threshold {settings.hot_confidence:.2f}"],
            ),
            LeadStatus.HANDED_OVER,
            notes=notes,
        )
    if scoring.score == "Warm":
        template = "clarify_questions" if qualification.missing_critical else "warm_followup"
        status = LeadStatus.NEEDS_INFO if template == "clarify_questions" else LeadStatus.FOLLOWUP_SENT
        return RoutingResult(
            RouteDecision(action="followup", template_id=template, reasons=[f"Warm at confidence {scoring.confidence:.2f}"]),
            status,
        )
    return RoutingResult(
        RouteDecision(action="nurture", template_id="nurture", reasons=[f"Cold at confidence {scoring.confidence:.2f}"]),
        LeadStatus.NURTURE,
    )
