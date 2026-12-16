"""Follow-up messages: approved templates, filled only with facts we hold.

The rule the business cares about: nothing goes out that promises a price, a
date, availability or a capability we have not confirmed. So the messages are
templates, not free generation, and every rendered body passes a claim check
before it can be sent. If a model is ever put behind this, the same check still
gates its output.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..config import Settings
from ..models import NormalizedLead, Qualification

NEED_LABELS = {
    "web_development": "the website work",
    "mobile_app": "the mobile app",
    "ai_automation": "the AI automation",
    "data_dashboard": "the dashboard and reporting work",
    "seo_marketing": "the marketing work",
    "ui_ux_design": "the design work",
    "other": "your project",
    None: "your project",
}

TEMPLATES: dict[str, dict[str, str]] = {
    "booking_invite": {
        "channel": "email",
        "body": (
            "Hi {first_name},\n\n"
            "Thanks for getting in touch about {need_label}. It sounds like a good fit for what we do.\n\n"
            "The next step is a 30-minute call to understand the scope and what a realistic timeline looks like. "
            "You can pick a slot here: {booking_link}\n\n"
            "If none of those work, reply with a time that suits you and I will make it work.\n\n"
            "Best,\n{owner_name}"
        ),
    },
    "warm_followup": {
        "channel": "email",
        "body": (
            "Hi {first_name},\n\n"
            "Thanks for the note about {need_label}. Before I can give you something useful, two quick questions:\n\n"
            "{question_1}\n{question_2}\n\n"
            "Reply whenever it suits you and I will come back with a concrete next step.\n\n"
            "Best,\n{owner_name}"
        ),
    },
    "clarify_questions": {
        "channel": "email",
        "body": (
            "Hi {first_name},\n\n"
            "Thanks for reaching out. So I can point you in the right direction:\n\n"
            "{question_1}\n{question_2}\n\n"
            "Best,\n{owner_name}"
        ),
    },
    "nurture": {
        "channel": "email",
        "body": (
            "Hi {first_name},\n\n"
            "Thanks for getting in touch. I have saved your details and will send the occasional note when we "
            "publish something relevant to {need_label}.\n\n"
            "If your plans change, just reply to this email. Reply STOP at any time and we will remove you.\n\n"
            "Best,\n{owner_name}"
        ),
    },
}

DEFAULT_QUESTIONS = [
    "What are you looking to build, and what would success look like for it?",
    "Do you have a budget range and a rough timeline in mind?",
]

_CLAIM_PATTERNS = [
    (re.compile(r"(₹|\$|€|£)\s?\d"), "a price"),
    (re.compile(r"\b\d[\d,]*\s?(k|thousand|lakh|lac|crore)\b", re.I), "a price"),
    (re.compile(r"\b(price|pricing|cost|fee|discount|quote of|invoice)\b", re.I), "a price"),
    (re.compile(r"\b(guarantee|guaranteed|100%|sla)\b", re.I), "a guarantee"),
    (re.compile(r"\b(we are available|availability|free on|booked until|slots? on)\b", re.I), "an availability claim"),
    (re.compile(r"\b(next week|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I), "a specific date"),
]


class FabricationError(RuntimeError):
    pass


def _first_name(lead: NormalizedLead) -> str:
    name = (lead.contact.name or "").strip()
    return name.split()[0] if name else "there"


def _owner_name(settings: Settings) -> str:
    local = settings.sales_owner.split("@")[0]
    return local.replace(".", " ").title()


@dataclass
class RenderedMessage:
    template_id: str
    channel: str
    body: str


def render(template_id: str, lead: NormalizedLead, qualification: Qualification, settings: Settings) -> RenderedMessage:
    template = TEMPLATES.get(template_id)
    if template is None:
        raise KeyError(f"unknown template {template_id!r}")
    questions = list(qualification.clarifying_questions) or DEFAULT_QUESTIONS
    while len(questions) < 2:
        questions.append(DEFAULT_QUESTIONS[len(questions)])
    body = template["body"].format(
        first_name=_first_name(lead),
        need_label=NEED_LABELS.get(qualification.need, "your project"),
        booking_link=settings.booking_link,
        owner_name=_owner_name(settings),
        question_1=f"1. {questions[0]}",
        question_2=f"2. {questions[1]}",
    )
    assert_no_fabricated_claims(body, settings)
    return RenderedMessage(template_id=template_id, channel=template["channel"], body=body)


def assert_no_fabricated_claims(body: str, settings: Settings) -> None:
    """Strip what the business has approved, then reject any remaining claim."""
    scrubbed = body.replace(settings.booking_link, "").replace(settings.sales_owner, "")
    for pattern, what in _CLAIM_PATTERNS:
        match = pattern.search(scrubbed)
        if match:
            raise FabricationError(f"message contains {what}: {match.group(0)!r}")
