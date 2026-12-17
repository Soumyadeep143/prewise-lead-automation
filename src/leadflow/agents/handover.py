"""Human handover: a queue a person actually works, with the reason attached."""

from __future__ import annotations

from ..models import NormalizedLead, Qualification, Scoring
from ..store import Store

SUGGESTED = {
    "hot_thin": "Call within the hour: strong signals, evidence thin enough that a person should confirm before a booking push.",
    "injection": "Read the message before replying: it tried to instruct the automation. The score was not changed; nothing has been sent.",
    "degraded": "The model call failed and this lead was scored by the deterministic fallback. Nothing was sent. Confirm the read before replying.",
    "sensitive": "Read before replying. Do not send an automated follow-up.",
    "low_confidence": "Review the message and decide whether to qualify manually or ask one question.",
    "no_contact": "Find a contact route (Instagram handle, form reply) before replying.",
    "cap": "Automated contact cap reached. Human decides whether to continue the thread.",
    "delivery": "Automated delivery failed. Send the follow-up manually.",
    "default": "Review the lead and decide the next step.",
}


def create_handover(
    store: Store,
    lead_id: str,
    reason: str,
    priority: str,
    lead: NormalizedLead,
    qualification: Qualification | None = None,
    scoring: Scoring | None = None,
    kind: str = "default",
) -> str:
    handover_id = store.add_handover(lead_id, reason, priority, SUGGESTED.get(kind, SUGGESTED["default"]))
    store.add_activity(
        lead_id,
        "handover_created",
        {
            "handover_id": handover_id,
            "reason": reason,
            "priority": priority,
            "score": scoring.score if scoring else None,
            "confidence": scoring.confidence if scoring else None,
            "need": qualification.need if qualification else None,
        },
    )
    return handover_id
