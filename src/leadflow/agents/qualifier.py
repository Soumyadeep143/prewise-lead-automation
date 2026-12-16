"""Qualify agent: extract structured facts, validate, repair, fall back."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..llm.base import Provider, ProviderError
from ..llm.reference import ReferenceProvider
from ..llm.structured import StructuredCall, StructuredOutputError, structured_call
from ..models import NormalizedLead, Qualification
from ..prompts import PromptPack
from ..store import Store


@dataclass
class QualifierResult:
    qualification: Qualification
    call: StructuredCall | None = None
    degraded: bool = False
    notes: list[str] = field(default_factory=list)


class Qualifier:
    def __init__(self, provider: Provider, pack: PromptPack, store: Store, max_attempts: int = 3) -> None:
        self.provider = provider
        self.pack = pack
        self.store = store
        self.max_attempts = max_attempts

    def run(self, lead: NormalizedLead, lead_id: str) -> QualifierResult:
        user = self.pack.qualify_user(lead)
        started = time.perf_counter()
        try:
            call = structured_call(
                self.provider,
                self.pack.qualify_system,
                user,
                Qualification,
                prompt_version=self.pack.version,
                max_attempts=self.max_attempts,
                max_tokens=700,
            )
            qualification = call.value  # type: ignore[assignment]
            result = QualifierResult(qualification=qualification, call=call)
        except (StructuredOutputError, ProviderError) as exc:
            # Fallback: deterministic extraction so a lead is never dropped because
            # the model was down or returned junk. The failure is queued, the lead
            # is marked degraded, and a human sees it in the audit log.
            self.store.enqueue_error(lead_id, "qualify", type(exc).__name__, {"error": str(exc)[:500]})
            self.store.log_audit(lead_id, "qualify_failed", model=getattr(self.provider, "model", ""),
                                 prompt_version=self.pack.version, input_text=lead.message_text,
                                 decision=type(exc).__name__)
            fallback = ReferenceProvider()
            call = structured_call(
                fallback, self.pack.qualify_system, user, Qualification,
                prompt_version=self.pack.version, max_attempts=1, max_tokens=700,
            )
            result = QualifierResult(
                qualification=call.value,  # type: ignore[arg-type]
                call=call,
                degraded=True,
                notes=[f"primary provider failed ({type(exc).__name__}); used reference fallback"],
            )

        # Contact details the channel already provided are facts; trust them over
        # anything the model inferred, and never let a model add a contact.
        if lead.contact.email:
            result.qualification.contact_email = lead.contact.email
        if lead.contact.phone:
            result.qualification.contact_phone = lead.contact.phone
        result.notes.append(f"qualify took {(time.perf_counter() - started) * 1000:.0f} ms")
        return result
