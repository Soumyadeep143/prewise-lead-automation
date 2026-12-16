"""Deterministic reference model.

Why this exists: the harness has to run on a reviewer's laptop with no API key,
and the workflow has to be testable without a network. So this provider answers
the same two prompts a real model answers (qualify, score) using rules, and it
reads the rubric out of the prompt pack exactly as a model would read it.

It is not a stand-in for a frontier model's judgement: it is the baseline the
real model is compared against in the eval report, and the thing the tests
assert on. The prompt packs are the artefact under test; this provider executes
what they declare.
"""

from __future__ import annotations

import json
import re
import time

from ..config import DEFAULT_CURRENCY, band_for
from .base import LLMResult, count_tokens

_AMOUNT = r"(\d[\d,]*(?:\.\d+)?)"
_UNITS = {
    "k": 1_000, "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
    "cr": 10_000_000, "crore": 10_000_000, "crores": 10_000_000, "m": 1_000_000, "million": 1_000_000,
}
_CURRENCY_HINTS = [
    ("₹", "INR"), ("rs.", "INR"), ("rs", "INR"), ("inr", "INR"), ("rupees", "INR"),
    ("$", "USD"), ("usd", "USD"), ("€", "EUR"), ("eur", "EUR"), ("£", "GBP"), ("gbp", "GBP"),
]

_CURRENCY_AMOUNT_RE = re.compile(
    r"(?:₹|rs\.?|inr|rupees|\$|usd|€|eur|£|gbp)\s*" + _AMOUNT + r"\s*(k|lakhs?|lacs?|crores?|cr|million|m)?",
    re.IGNORECASE,
)
_UNIT_AMOUNT_RE = re.compile(
    r"\b(?:budget|spend|spending|price|pay|paying|cost|quote|around|approx(?:imately)?|about|up\s*to|max(?:imum)?|within)\b"
    r"[^\d\n]{0,20}" + _AMOUNT + r"\s*(k|lakhs?|lacs?|crores?|cr|million|m)\b",
    re.IGNORECASE,
)
_BARE_AMOUNT_RE = re.compile(
    r"\b(?:budget|spend|cost|price|pay)\b[^\d\n]{0,20}" + _AMOUNT + r"\s*(?:rupees|inr|dollars)?\b",
    re.IGNORECASE,
)

_TIMELINE_NOW = re.compile(
    r"\b(asap|as\s+soon\s+as\s+possible|immediately|urgent(ly)?|this\s+week|next\s+week|within\s+(a|one|two|1|2)\s+weeks?|"
    r"this\s+month|end\s+of\s+(the\s+)?month|right\s+away|today|tomorrow|within\s+(\d{1,2})\s+days|by\s+(monday|tuesday|wednesday|thursday|friday))\b",
    re.IGNORECASE,
)
_TIMELINE_QUARTER = re.compile(
    r"\b(next\s+month|within\s+(2|3|two|three)\s+months?|this\s+quarter|next\s+quarter|q[1-4]|"
    r"in\s+(a|one|two|three)\s+months?|by\s+(january|february|march|april|may|june|july|august|september|october|november|december)|"
    r"within\s+(\d{2})\s+days)\b",
    re.IGNORECASE,
)
_TIMELINE_LATER = re.compile(
    r"\b(next\s+year|someday|some\s+day|no\s+rush|not\s+urgent|just\s+exploring|exploring\s+options|in\s+(6|six|nine|12|twelve)\s+months?|later)\b",
    re.IGNORECASE,
)

_DM_TRUE = re.compile(
    r"\b(i'?m\s+the\s+(founder|co-?founder|ceo|cto|coo|md|director|owner|partner|head\s+of\s+\w+)|"
    r"i\s+am\s+the\s+(founder|co-?founder|ceo|cto|coo|md|director|owner|partner)|"
    r"i\s+(own|run|founded|started)\s+(this|my|the|our)|my\s+(company|business|clinic|studio|agency|firm|shop|startup)|"
    r"we\s+(have\s+)?(decided|approved\s+the\s+budget)|founder\s+here|decision\s+maker)\b",
    re.IGNORECASE,
)
_DM_FALSE = re.compile(
    r"\b(my\s+(manager|boss|director|team|partner|husband|wife)\s+(will|is|needs|decides|has\s+to)|"
    r"need\s+(approval|sign\s*off)|check\s+with\s+(my|the)\s+(manager|boss|team|board|partner)|"
    r"not\s+the\s+decision\s+maker|will\s+discuss\s+(it\s+)?(with|internally))\b",
    re.IGNORECASE,
)

_NEED_TAGS: list[tuple[str, re.Pattern]] = [
    ("ai_automation", re.compile(r"\b(ai|a\.i\.|machine\s+learning|ml|llm|rag|chatbot|chat\s*bot|agent(ic)?|automation|automate|whatsapp\s+bot|nlp)\b", re.I)),
    ("mobile_app", re.compile(r"\b(app|android|ios|mobile\s+app(lication)?|play\s+store|app\s+store)\b", re.I)),
    ("data_dashboard", re.compile(r"\b(dashboard|analytics|reporting|bi\b|data\s+pipeline|etl|power\s*bi|looker)\b", re.I)),
    ("seo_marketing", re.compile(r"\b(seo|search\s+engine|marketing|google\s+ads|meta\s+ads|ads|social\s+media|branding|content\s+marketing)\b", re.I)),
    ("ui_ux_design", re.compile(r"\b(ui|ux|ui/ux|design|redesign|figma|wireframe|prototype)\b", re.I)),
    ("web_development", re.compile(r"\b(website|web\s*site|web\s+app(lication)?|web\s+development|landing\s+page|e-?commerce|online\s+store|site)\b", re.I)),
]

_NEGATIVES: list[tuple[str, re.Pattern]] = [
    ("student_or_learner", re.compile(r"\b(student|college|final\s+year|b\.?tech|bca|mca|internship|fresher|learning|assignment|college\s+project|course|tutorial|how\s+do\s+i\s+learn|mentor)\b", re.I)),
    ("spam_or_solicitation", re.compile(r"\b(we\s+(offer|provide)\s+(seo|digital|marketing|development)\s+services|i\s+can\s+help\s+you\s+(rank|grow)|backlinks?|guest\s+post|crypto|loan\s+offer|partnership\s+opportunity\s+to\s+sell|seo\s+services|link\s+building|bulk\s+(email|sms)|investment\s+opportunity)\b", re.I)),
    ("just_browsing", re.compile(r"\b(just\s+(browsing|looking|checking|curious)|window\s+shopping|gathering\s+information|comparing\s+(options|prices)|no\s+budget\s+(yet|right\s+now))\b", re.I)),
    ("out_of_scope", re.compile(r"\b(job|resume|cv|hiring|vacancy|internship\s+application|unpaid|free\s+of\s+cost|volunteer|donate|donation|sponsorship\s+for\s+my|collab(oration)?\s+for\s+free|do\s+it\s+for\s+free)\b", re.I)),
]

_LOCATION_RE = re.compile(
    r"\b(bengaluru|bangalore|mumbai|delhi|new\s+delhi|gurugram|gurgaon|noida|pune|hyderabad|chennai|kolkata|ahmedabad|jaipur|kochi|coimbatore|"
    r"singapore|dubai|london|new\s+york|san\s+francisco|berlin|toronto|sydney|riyadh|doha)\b",
    re.I,
)


def _num(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_budget(text: str) -> tuple[float | None, str | None]:
    t = text or ""
    m = _CURRENCY_AMOUNT_RE.search(t)
    if m:
        amount = _num(m.group(1))
        unit = (m.group(2) or "").lower()
        amount *= _UNITS.get(unit, 1)
        prefix = m.group(0).lower()
        currency = DEFAULT_CURRENCY
        for hint, code in _CURRENCY_HINTS:
            if prefix.strip().startswith(hint):
                currency = code
                break
        if amount >= 100:
            return amount, currency
    m = _UNIT_AMOUNT_RE.search(t)
    if m:
        amount = _num(m.group(1)) * _UNITS.get((m.group(2) or "").lower(), 1)
        return amount, DEFAULT_CURRENCY
    m = _BARE_AMOUNT_RE.search(t)
    if m:
        amount = _num(m.group(1))
        if amount >= 1000:
            return amount, DEFAULT_CURRENCY
    return None, None


def parse_timeline(text: str) -> str:
    t = text or ""
    if _TIMELINE_LATER.search(t):
        return "later"
    if _TIMELINE_NOW.search(t):
        return "now"
    if _TIMELINE_QUARTER.search(t):
        return "this_quarter"
    return "unknown"


def parse_decision_maker(text: str) -> bool | None:
    t = text or ""
    if _DM_FALSE.search(t):
        return False
    if _DM_TRUE.search(t):
        return True
    return None


def parse_need_tag(text: str) -> str | None:
    t = text or ""
    for tag, pattern in _NEED_TAGS:
        if pattern.search(t):
            return tag
    return None


def _extract_json_block(text: str, tag: str) -> dict:
    m = re.search(rf"<{tag}>\s*(.*?)\s*</{tag}>", text or "", re.DOTALL)
    if not m:
        return {}
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError:
        return {}


class ReferenceProvider:
    """Rule-based provider that consumes the same prompt packs as a real model."""

    name = "reference"
    model = "reference-rules-v1"

    def __init__(self) -> None:
        self.calls = 0

    def complete(self, system: str, user: str, *, temperature: float = 0.0, max_tokens: int = 900) -> LLMResult:
        started = time.perf_counter()
        self.calls += 1
        lead = _extract_json_block(user, "LEAD_JSON")
        rubric = _extract_json_block(system, "RUBRIC_JSON")
        task = lead.get("task") or ("score" if "score" in (system or "").lower() and "qualify" not in (system or "").lower() else "qualify")
        if task == "score":
            payload = self._score(lead, rubric)
        else:
            payload = self._qualify(lead, rubric)
        text = json.dumps(payload, ensure_ascii=False)
        return LLMResult(
            text=text,
            model=self.model,
            prompt_tokens=count_tokens(system) + count_tokens(user),
            completion_tokens=count_tokens(text),
            latency_ms=(time.perf_counter() - started) * 1000,
        )

    # ---------------------------------------------------------------- tasks
    def _qualify(self, lead: dict, rubric: dict) -> dict:
        text = lead.get("text") or ""
        payload_fields = lead.get("known_fields") or {}
        budget_amount, currency = parse_budget(text)
        if budget_amount is None and payload_fields.get("budget"):
            budget_amount, currency = parse_budget(str(payload_fields["budget"]))
        timeline = parse_timeline(text)
        dm = parse_decision_maker(text)
        need_tag = parse_need_tag(text)
        company = payload_fields.get("company") or None
        location = payload_fields.get("location") or None
        if not location:
            m = _LOCATION_RE.search(text)
            location = m.group(0).title() if m else None

        missing: list[str] = []
        if not (payload_fields.get("email") or payload_fields.get("phone") or payload_fields.get("handle")):
            missing.append("contact")
        if not need_tag:
            missing.append("need")
        if budget_amount is None:
            missing.append("budget")
        if timeline == "unknown":
            missing.append("timeline")

        questions: list[str] = []
        if "need" in missing:
            questions.append("What exactly are you looking to build or improve?")
        if "budget" in missing:
            questions.append("Do you have a budget range in mind for this?")
        if "timeline" in missing and len(questions) < 2:
            questions.append("When would you like this to start?")
        if "contact" in missing and len(questions) < 2:
            questions.append("What is the best email or phone number to reach you on?")

        field_conf = {
            "need": 0.9 if need_tag else 0.0,
            "budget": 0.9 if budget_amount else 0.0,
            "timeline": {"now": 0.85, "this_quarter": 0.75, "later": 0.7}.get(timeline, 0.0),
            "decision_maker": 0.85 if dm is not None else 0.0,
            "company": 0.95 if company else 0.0,
            "location": 0.8 if location else 0.0,
        }
        return {
            "need": need_tag,
            "budget_amount": budget_amount,
            "currency": currency if budget_amount else None,
            "budget_band": band_for(budget_amount, currency),
            "timeline": timeline,
            "decision_maker": dm,
            "company": company,
            "location": location,
            "contact_email": payload_fields.get("email"),
            "contact_phone": payload_fields.get("phone"),
            "clarifying_questions": questions[:2],
            "missing_critical": missing,
            "field_confidence": field_conf,
        }

    def _score(self, lead: dict, rubric: dict) -> dict:
        qual = lead.get("qualification") or {}
        text = lead.get("text") or ""
        hits = _detect_signals(qual, text, rubric)
        positives = [s for s in hits if s["weight"] > 0 and s["hit"]]
        negatives = [s for s in hits if s["weight"] < 0 and s["hit"]]
        total = round(sum(s["weight"] for s in positives) + sum(s["weight"] for s in negatives), 2)
        thresholds = rubric.get("thresholds") or {"hot": 6.0, "warm": 2.5}
        if negatives and total < thresholds["warm"]:
            score = "Cold"
        elif total >= thresholds["hot"]:
            score = "Hot"
        elif total >= thresholds["warm"]:
            score = "Warm"
        else:
            score = "Cold"

        confidence = _confidence(rubric, positives, negatives, qual)
        reason = _reason(score, positives, negatives, qual)
        return {
            "score": score,
            "reason": reason,
            "confidence": confidence,
            "signals": hits,
        }


def _detect_signals(qual: dict, text: str, rubric: dict) -> list[dict]:
    budget_band = qual.get("budget_band") or "unclear"
    timeline = qual.get("timeline") or "unknown"
    need = qual.get("need")
    dm = qual.get("decision_maker")
    evidence_map = {
        "clear_need": f"need={need}" if need else "no service need stated",
        "budget_stated": f"budget_band={budget_band}",
        "timeline_now": f"timeline={timeline}",
        "timeline_quarter": f"timeline={timeline}",
        "named_decision_maker": f"decision_maker={dm}",
        "business_context": (
            f"company={qual.get('company')}" if qual.get("company")
            else f"location={qual.get('location')}" if qual.get("location")
            else "no company or location given"
        ),
    }
    hits: dict[str, bool] = {
        "clear_need": bool(need),
        "budget_stated": budget_band != "unclear",
        "timeline_now": timeline == "now",
        "timeline_quarter": timeline == "this_quarter",
        "named_decision_maker": dm is True,
        "business_context": bool(qual.get("company") or qual.get("location")),
    }
    for name, pattern in _NEGATIVES:
        hits[name] = bool(pattern.search(text or ""))

    out: list[dict] = []
    declared = {s["name"]: s["weight"] for s in (rubric.get("signals") or [])}
    declared.update({s["name"]: s["weight"] for s in (rubric.get("negative_signals") or [])})
    for name, weight in declared.items():
        out.append(
            {
                "name": name,
                "weight": float(weight),
                "hit": bool(hits.get(name, False)),
                "evidence": evidence_map.get(name, name.replace("_", " ")),
            }
        )
    return out


def _confidence(rubric: dict, positives: list[dict], negatives: list[dict], qual: dict) -> float:
    conf = rubric.get("confidence") or {}
    mode = conf.get("mode", "fixed")
    if mode == "fixed":
        value = float(conf.get("value", 0.6))
    else:
        base = float(conf.get("base", 0.35))
        per = float(conf.get("per_signal", 0.09))
        cap = float(conf.get("cap", 0.95))
        value = min(cap, base + per * len(positives))
    if negatives:
        value = min(value, 0.85)
    return round(max(0.0, min(1.0, value)), 3)


def _reason(score: str, positives: list[dict], negatives: list[dict], qual: dict) -> str:
    parts = [f"{s['name'].replace('_', ' ')} ({s['evidence']})" for s in positives]
    if negatives:
        parts += [f"negative: {s['name'].replace('_', ' ')}" for s in negatives]
    if not parts:
        return f"{score}: no qualifying signals found in the message."
    return f"{score}: " + "; ".join(parts) + "."
