"""Score agent: model judgement, then deterministic guards from the rubric.

Guards live in code and can only lower a score. That is deliberate: it means a
model (or a prompt-injected lead) can never promote itself, and the rubric that
ships in the prompt pack is the same one the code enforces.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..llm.base import Provider, ProviderError
from ..llm.reference import ReferenceProvider
from ..llm.structured import StructuredCall, StructuredOutputError, structured_call
from ..models import NormalizedLead, Qualification, Scoring
from ..prompts import PromptPack
from ..store import Store


@dataclass
class ScoreResult:
    scoring: Scoring
    call: StructuredCall | None = None
    guard_notes: list[str] = field(default_factory=list)
    degraded: bool = False


def apply_guards(scoring: Scoring, qualification: Qualification, rubric: dict) -> tuple[Scoring, list[str]]:
    guards = set(rubric.get("guards") or [])
    notes: list[str] = []
    score = scoring.score
    hits = {s.name for s in scoring.signals if s.hit}

    if score == "Hot" and "no_hot_without_budget" in guards and qualification.budget_band == "unclear":
        score = "Warm"
        notes.append("no budget stated: Hot capped to Warm")
    if score == "Hot" and "no_hot_without_decision_maker" in guards and qualification.decision_maker is not True:
        score = "Warm"
        notes.append("no named decision maker: Hot capped to Warm")
    if score == "Hot" and "no_hot_without_urgent_timeline" in guards and qualification.timeline not in ("now", "this_quarter"):
        score = "Warm"
        notes.append(f"timeline is {qualification.timeline}: Hot capped to Warm")
    if "cold_on_spam" in guards and "spam_or_solicitation" in hits:
        score = "Cold"
        notes.append("spam or solicitation: forced Cold")
    if "cold_on_out_of_scope" in guards and "out_of_scope" in hits:
        score = "Cold"
        notes.append("out of scope: forced Cold")

    if score != scoring.score:
        reason = f"{scoring.reason} [guard: {notes[-1]}]".strip()
        scoring = scoring.model_copy(update={"score": score, "reason": reason})
    return scoring, notes


class Scorer:
    def __init__(self, provider: Provider, pack: PromptPack, store: Store, max_attempts: int = 3) -> None:
        self.provider = provider
        self.pack = pack
        self.store = store
        self.max_attempts = max_attempts

    def run(self, lead: NormalizedLead, lead_id: str, qualification: Qualification) -> ScoreResult:
        user = self.pack.score_user(lead, qualification)
        started = time.perf_counter()
        degraded = False
        try:
            call = structured_call(
                self.provider, self.pack.score_system, user, Scoring,
                prompt_version=self.pack.version, max_attempts=self.max_attempts, max_tokens=600,
            )
        except (StructuredOutputError, ProviderError) as exc:
            self.store.enqueue_error(lead_id, "score", type(exc).__name__, {"error": str(exc)[:500]})
            self.store.log_audit(lead_id, "score_failed", model=getattr(self.provider, "model", ""),
                                 prompt_version=self.pack.version, decision=type(exc).__name__)
            degraded = True
            call = structured_call(
                ReferenceProvider(), self.pack.score_system, user, Scoring,
                prompt_version=self.pack.version, max_attempts=1, max_tokens=600,
            )
        scoring: Scoring = call.value  # type: ignore[assignment]

        # Drop signals the pack does not declare: a model cannot invent a weight.
        declared = {s["name"]: float(s["weight"]) for s in (self.pack.rubric.get("signals") or [])}
        declared.update({s["name"]: float(s["weight"]) for s in (self.pack.rubric.get("negative_signals") or [])})
        kept = []
        for signal in scoring.signals:
            if signal.name in declared:
                kept.append(signal.model_copy(update={"weight": declared[signal.name]}))
        scoring = scoring.model_copy(update={"signals": kept})

        scoring, guard_notes = apply_guards(scoring, qualification, self.pack.rubric)
        if guard_notes:
            self.store.log_audit(lead_id, "score_guards", prompt_version=self.pack.version,
                                 output={"guards": guard_notes}, decision=scoring.score)
        self.store.log_audit(
            lead_id, "score", model=call.model, prompt_version=self.pack.version,
            input_text=lead.message_text, output=scoring.model_dump(), decision=scoring.score,
            latency_ms=call.latency_ms, prompt_tokens=call.prompt_tokens,
            completion_tokens=call.completion_tokens,
        )
        _ = time.perf_counter() - started
        return ScoreResult(scoring=scoring, call=call, guard_notes=guard_notes, degraded=degraded)
