"""Delivery with retries and a failure path.

Simulated by default: the message is rendered, written to the messages table and
logged, which is what the brief allows ("follow-ups may be simulated, explain
your choice"). SMTP is wired for the real thing: set LEADFLOW_DELIVERY=smtp and
the SMTP_* variables. Delivery failure never loses the lead: it retries, then
queues the error and hands the lead to a human.
"""

from __future__ import annotations

import smtplib
import time
from dataclasses import dataclass
from email.message import EmailMessage

from .config import Settings
from .models import NormalizedLead
from .store import Store


class DeliveryError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class DeliveryResult:
    message_id: str | None
    status: str
    attempts: int
    skipped_reason: str | None = None


class Delivery:
    def __init__(self, settings: Settings, store: Store, max_attempts: int = 3) -> None:
        self.settings = settings
        self.store = store
        self.max_attempts = max_attempts

    def send(
        self,
        lead: NormalizedLead,
        lead_id: str,
        channel: str,
        body: str,
        template_id: str,
        dedupe_key: str,
    ) -> DeliveryResult:
        if self.settings.delivery == "simulated":
            message_id = self.store.add_message(lead_id, channel, body, template_id, dedupe_key, status="simulated")
            if message_id is None:
                return DeliveryResult(None, "duplicate", 0, "identical message already sent")
            return DeliveryResult(message_id, "simulated", 1)

        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                self._send_smtp(lead, body)
                message_id = self.store.add_message(lead_id, channel, body, template_id, dedupe_key, status="sent")
                if message_id is None:
                    return DeliveryResult(None, "duplicate", attempt, "identical message already sent")
                return DeliveryResult(message_id, "sent", attempt)
            except DeliveryError as exc:
                last_error = exc
                if not exc.retryable:
                    break
                time.sleep(0.05 * attempt)
        self.store.enqueue_error(lead_id, "delivery", type(last_error).__name__, {"error": str(last_error)[:300]})
        return DeliveryResult(None, "failed", self.max_attempts, str(last_error))

    def _send_smtp(self, lead: NormalizedLead, body: str) -> None:  # pragma: no cover - needs credentials
        if not (self.settings.smtp_host and self.settings.smtp_user):
            raise DeliveryError("SMTP is not configured", retryable=False)
        if not lead.contact.email:
            raise DeliveryError("lead has no email address", retryable=False)
        msg = EmailMessage()
        msg["From"] = self.settings.smtp_from
        msg["To"] = lead.contact.email
        msg["Subject"] = "Following up on your enquiry"
        msg.set_content(body)
        try:
            with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=15) as smtp:
                smtp.starttls()
                smtp.login(self.settings.smtp_user, self.settings.smtp_password)
                smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as exc:
            raise DeliveryError(f"smtp failure: {exc}", retryable=True) from exc
