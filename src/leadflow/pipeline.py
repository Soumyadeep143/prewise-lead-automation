"""The workflow: Capture -> Qualify -> Store -> Score -> Act.

Order matters. Guardrails run before the model sees the message, the store is
written at every stage so a crash leaves an auditable trail, and the routing
decision is code, so the model cannot send anything by itself.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .agents.followup import FabricationError, render
from .agents.handover import create_handover
from .agents.qualifier import Qualifier
from .agents.router import RoutingResult, route
from .agents.scorer import Scorer
from .config import Settings
from .dedupe import find_duplicate, register_identities
from .delivery import Delivery
from .guardrails import detect_sensitive, is_opt_out, mask_pii, screen_injection
from .metrics import cost_usd
from .models import LeadStatus, NormalizedLead, PipelineResult, RouteDecision, Source
from .normalize import PayloadError, normalize
from .prompts import PromptPack, load_pack
from .store import Store
from .llm.factory import build_provider


@dataclass
class Pipeline:
    settings: Settings
    store: Store
    pack: PromptPack
    qualifier: Qualifier
    scorer: Scorer
    delivery: Delivery

    @classmethod
    def build(cls, settings: Settings | None = None, store: Store | None = None, prompt_version: str | None = None) -> "Pipeline":
        settings = settings or Settings.from_env()
        store = store or Store(settings.db_path)
        pack = load_pack(prompt_version or settings.prompt_version)
        provider = build_provider(settings)
        return cls(
            settings=settings,
            store=store,
            pack=pack,
            qualifier=Qualifier(provider, pack, store, settings.structured_max_attempts),
            scorer=Scorer(provider, pack, store, settings.structured_max_attempts),
            delivery=Delivery(settings, store),
        )

    # ------------------------------------------------------------------ entry
    def process_payload(self, source: str, payload: dict) -> list[PipelineResult]:
        try:
            leads = normalize(source, payload)
        except PayloadError as exc:
            self.store.enqueue_error(None, "capture", type(exc).__name__, {"error": str(exc), "source": source})
            raise
        return [self.process_lead(lead) for lead in leads]

    def process_lead(self, lead: NormalizedLead) -> PipelineResult:
        started = time.perf_counter()
        replay_of = self.store.seen_event(lead.source_event_id)
        if replay_of:
            existing = self.store.get_lead(replay_of) or {}
            return PipelineResult(
                lead_id=replay_of,
                source=lead.source,
                status=LeadStatus(existing.get("status", LeadStatus.NEW.value)),
                score=existing.get("score"),
                confidence=existing.get("confidence"),
                idempotent_replay=True,
                latency_ms=(time.perf_counter() - started) * 1000,
                prompt_version=self.pack.version,
            )

        original_text = lead.message_text or ""
        injection_flagged, injection_hits, cleaned_text = screen_injection(original_text)
        sensitive_flags = detect_sensitive(original_text)

        if is_opt_out(original_text):
            return self._record_opt_out(lead, started)

        duplicate_of = find_duplicate(self.store, lead)
        if duplicate_of:
            return self._merge_duplicate(lead, duplicate_of, started)

        lead_id = self.store.create_lead(lead, self.settings.sales_owner)
        register_identities(self.store, lead_id, lead)
        self.store.mark_event(lead.source_event_id, lead_id)
        self.store.add_activity(
            lead_id,
            "captured",
            {"source": lead.source.value, "source_event_id": lead.source_event_id, "channel": lead.channel_meta},
        )
        self.store.log_audit(
            lead_id, "capture", input_text=original_text,
            output={"source_event_id": lead.source_event_id, "source": lead.source.value,
                    "injection_flagged": injection_flagged, "injection_hits": injection_hits,
                    "sensitive_flags": sensitive_flags},
            decision="accepted",
        )
        self.store.set_status(lead_id, LeadStatus.QUALIFYING)

        if injection_flagged:
            # A message that tries to instruct the model is discarded as evidence.
            # The lead is qualified and scored on channel facts only (name, company,
            # contact) and a human decides. Nothing in the injected text can move a
            # score, not even a stray "immediately" that would read as urgency.
            work_lead = lead.model_copy(update={"message_text": ""})
            self.store.log_audit(
                lead_id, "injection_screened", input_text=original_text,
                output={"hits": injection_hits, "action": "message discarded as evidence"},
                decision="flagged",
            )
        else:
            work_lead = lead.model_copy(update={"message_text": cleaned_text})
        qualification = self.qualifier.run(work_lead, lead_id)
        self.store.save_qualification(lead_id, qualification.qualification)
        self.store.add_activity(
            lead_id,
            "qualified",
            {"need": qualification.qualification.need,
             "budget_band": qualification.qualification.budget_band,
             "timeline": qualification.qualification.timeline,
             "missing_critical": qualification.qualification.missing_critical},
        )

        scoring = self.scorer.run(work_lead, lead_id, qualification.qualification)
        self.store.save_score(lead_id, scoring.scoring)
        self.store.add_activity(
            lead_id,
            "scored",
            {"score": scoring.scoring.score, "confidence": scoring.scoring.confidence,
             "reason": scoring.scoring.reason, "guards": scoring.guard_notes},
        )
        self.store.set_status(lead_id, LeadStatus.SCORED)

        lead_row = self.store.get_lead(lead_id) or {}
        routing = route(
            self.settings,
            work_lead,
            qualification.qualification,
            scoring.scoring,
            sensitive_flags,
            injection_flagged,
            int(lead_row.get("messages_sent") or 0),
        )

        degraded = qualification.degraded or scoring.degraded
        if degraded and routing.decision.action != "handover":
            # A fallback model may read the lead, but it may not speak to a
            # stranger on the business's behalf. The lead keeps its score and
            # goes to a person instead of an inbox.
            routing = RoutingResult(
                RouteDecision(
                    action="handover",
                    priority="high",
                    reasons=["model unavailable: scored by the deterministic fallback, so a human confirms before contact"],
                ),
                LeadStatus.HANDED_OVER,
                routing.notes + ["degraded: no automated message sent"],
            )

        handover_id: str | None = None
        messages_sent = 0
        if routing.decision.action == "handover":
            kind = "sensitive" if sensitive_flags else (
                "degraded" if degraded else
                "injection" if injection_flagged else
                "hot_thin" if scoring.scoring.score == "Hot" else
                "no_contact" if not work_lead.has_contact else "low_confidence"
            )
            handover_id = create_handover(
                self.store, lead_id, "; ".join(routing.decision.reasons), routing.decision.priority,
                work_lead, qualification.qualification, scoring.scoring, kind=kind,
            )
        else:
            try:
                rendered = render(routing.decision.template_id or "warm_followup", work_lead,
                                  qualification.qualification, self.settings)
                # Reply on the channel the lead actually used: a DM cannot be
                # answered by email, and an email lead should not get a DM.
                channel = rendered.channel
                if not work_lead.contact.email:
                    channel = "instagram_dm" if work_lead.contact.instagram_handle else "sms"
                delivery = self.delivery.send(
                    work_lead, lead_id, channel, rendered.body, rendered.template_id,
                    dedupe_key=f"{lead_id}:{rendered.template_id}",
                )
                if delivery.status in ("sent", "simulated"):
                    messages_sent = 1
                    self.store.add_activity(lead_id, "message_sent",
                                            {"template": rendered.template_id, "channel": channel,
                                             "status": delivery.status})
                elif delivery.status == "duplicate":
                    self.store.add_activity(lead_id, "message_skipped", {"reason": "duplicate message"})
                else:
                    handover_id = create_handover(
                        self.store, lead_id, f"delivery failed: {delivery.skipped_reason}", "high",
                        work_lead, qualification.qualification, scoring.scoring, kind="delivery",
                    )
                    routing = RoutingResult(
                        RouteDecision(action="handover", priority="high",
                                      reasons=[f"delivery failed: {delivery.skipped_reason}"]),
                        LeadStatus.HANDED_OVER,
                        routing.notes,
                    )
            except FabricationError as exc:
                self.store.enqueue_error(lead_id, "followup", "FabricationError", {"error": str(exc)})
                handover_id = create_handover(
                    self.store, lead_id, f"message blocked by claim check: {exc}", "high",
                    work_lead, qualification.qualification, scoring.scoring, kind="default",
                )
                routing = RoutingResult(
                    RouteDecision(action="handover", priority="high",
                                  reasons=[f"message blocked by claim check: {exc}"]),
                    LeadStatus.HANDED_OVER,
                    routing.notes,
                )

        try:
            self.store.set_status(lead_id, routing.status)
        except Exception as exc:  # noqa: BLE001 - recorded, never fatal
            self.store.enqueue_error(lead_id, "status", type(exc).__name__, {"error": str(exc)})

        self.store.log_audit(
            lead_id, "act", model=scoring.call.model if scoring.call else None,
            prompt_version=self.pack.version, output={"route": routing.decision.model_dump(),
                                                     "guard_notes": scoring.guard_notes,
                                                     "routing_notes": routing.notes},
            decision=routing.decision.action, action=f"messages={messages_sent} handover={bool(handover_id)}",
        )

        prompt_tokens = (qualification.call.prompt_tokens if qualification.call else 0) + (
            scoring.call.prompt_tokens if scoring.call else 0)
        completion_tokens = (qualification.call.completion_tokens if qualification.call else 0) + (
            scoring.call.completion_tokens if scoring.call else 0)
        model = scoring.call.model if scoring.call else ""

        return PipelineResult(
            lead_id=lead_id,
            source=lead.source,
            status=routing.status,
            score=scoring.scoring.score,
            confidence=scoring.scoring.confidence,
            action=routing.decision.action,
            duplicate=False,
            idempotent_replay=False,
            injection_flagged=injection_flagged,
            sensitive_flags=sensitive_flags,
            messages_sent=messages_sent,
            handover_id=handover_id,
            degraded=qualification.degraded or scoring.degraded,
            latency_ms=(time.perf_counter() - started) * 1000,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd(model, prompt_tokens, completion_tokens),
            prompt_version=self.pack.version,
            model=model,
        )

    # ---------------------------------------------------------------- helpers
    def _record_opt_out(self, lead: NormalizedLead, started: float) -> PipelineResult:
        existing = find_duplicate(self.store, lead)
        lead_id = existing or self.store.create_lead(lead, self.settings.sales_owner)
        register_identities(self.store, lead_id, lead)
        self.store.mark_event(lead.source_event_id, lead_id)
        self.store.update_lead(lead_id, opted_out=1)
        self.store.add_activity(lead_id, "opted_out", {"source_event_id": lead.source_event_id,
                                                       "text_masked": mask_pii(lead.message_text)})
        row = self.store.get_lead(lead_id) or {}
        if row.get("status") not in (LeadStatus.OPTED_OUT.value,):
            try:
                self.store.set_status(lead_id, LeadStatus.OPTED_OUT)
            except Exception as exc:  # noqa: BLE001
                self.store.enqueue_error(lead_id, "status", type(exc).__name__, {"error": str(exc)})
                self.store.update_lead(lead_id, status=LeadStatus.OPTED_OUT.value)
        self.store.log_audit(lead_id, "opt_out", input_text=lead.message_text, decision="suppressed")
        return PipelineResult(
            lead_id=lead_id, source=lead.source, status=LeadStatus.OPTED_OUT,
            duplicate=bool(existing), latency_ms=(time.perf_counter() - started) * 1000,
            prompt_version=self.pack.version,
        )

    def _merge_duplicate(self, lead: NormalizedLead, lead_id: str, started: float) -> PipelineResult:
        register_identities(self.store, lead_id, lead)
        self.store.note_source(lead_id, lead.source.value)
        self.store.mark_event(lead.source_event_id, lead_id)
        self.store.add_activity(
            lead_id, "duplicate_merged",
            {"source": lead.source.value, "source_event_id": lead.source_event_id,
             "text_masked": mask_pii(lead.message_text)},
        )
        existing = self.store.get_lead(lead_id) or {}
        # Fill a gap rather than overwrite: a second channel often brings the
        # contact detail the first one lacked.
        patch = {}
        for field in ("email", "phone", "instagram_handle", "name", "company"):
            if not existing.get(field) and getattr(lead.contact, field, None):
                patch[field] = getattr(lead.contact, field)
        if patch:
            self.store.update_lead(lead_id, **patch)
        self.store.log_audit(lead_id, "dedupe", input_text=lead.message_text,
                             output={"merged_event": lead.source_event_id, "patched": list(patch)},
                             decision="merged")
        return PipelineResult(
            lead_id=lead_id, source=lead.source, status=LeadStatus(existing.get("status", "new")),
            score=existing.get("score"), confidence=existing.get("confidence"),
            duplicate=True, latency_ms=(time.perf_counter() - started) * 1000,
            prompt_version=self.pack.version,
        )


def build_pipeline(settings: Settings | None = None, prompt_version: str | None = None) -> Pipeline:
    return Pipeline.build(settings=settings, prompt_version=prompt_version)


__all__ = ["Pipeline", "build_pipeline", "Source"]
