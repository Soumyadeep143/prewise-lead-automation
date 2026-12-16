"""Channel adapters: raw Instagram and website payloads -> NormalizedLead.

Real Meta API access needs business approval, so these are the two payload
shapes Meta and a typical website form actually send, replayed through the same
webhook path a live integration would use. Adding a real integration means
adding an adapter here, nothing else changes.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .models import Contact, NormalizedLead, Source


class PayloadError(ValueError):
    """The payload is not a shape we recognise. Goes to the error queue."""


def _stable_event_id(prefix: str, payload: dict) -> str:
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"{prefix}:hash:{digest}"


def _ts(value) -> str:
    try:
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 1e11 else value
            return datetime.fromtimestamp(seconds, tz=timezone.utc).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        pass
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _field_map(field_data: list[dict]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in field_data or []:
        name = (item.get("name") or "").lower()
        values = item.get("values") or []
        if name and values:
            out[name] = str(values[0])
    return out


_IG_NAME_KEYS = ("full_name", "name", "first_name")
_IG_EMAIL_KEYS = ("email", "email_address")
_IG_PHONE_KEYS = ("phone_number", "phone")
_IG_COMPANY_KEYS = ("company_name", "company")
_IG_MESSAGE_KEYS = ("message", "your_message", "comments", "enquiry", "inquiry", "how_can_we_help")


def _from_field_map(fields: dict[str, str]) -> tuple[Contact, str]:
    def first(keys: tuple[str, ...]) -> str | None:
        for k in keys:
            if fields.get(k):
                return fields[k]
        return None

    contact = Contact(
        name=first(_IG_NAME_KEYS),
        email=first(_IG_EMAIL_KEYS),
        phone=first(_IG_PHONE_KEYS),
        company=first(_IG_COMPANY_KEYS),
        location=fields.get("city") or fields.get("location"),
    )
    message = first(_IG_MESSAGE_KEYS) or ""
    return contact, message


def normalize_instagram(payload: dict) -> list[NormalizedLead]:
    if not isinstance(payload, dict):
        raise PayloadError("instagram payload must be an object")
    entries = payload.get("entry")
    if not isinstance(entries, list) or not entries:
        raise PayloadError("instagram payload has no entry[]")

    leads: list[NormalizedLead] = []
    for entry in entries:
        # 1. Direct message (Messenger-style messaging array)
        for msg in entry.get("messaging") or []:
            body = (msg.get("message") or {}).get("text") or ""
            if not body:
                continue
            sender_id = str((msg.get("sender") or {}).get("id") or "")
            leads.append(
                NormalizedLead(
                    source=Source.INSTAGRAM,
                    source_event_id=f"ig:dm:{msg.get('message', {}).get('mid') or _stable_event_id('igdm', msg)}",
                    received_at=_ts(msg.get("timestamp")),
                    contact=Contact(instagram_handle=sender_id or None),
                    message_text=body,
                    channel_meta={"kind": "dm", "ig_account": str(entry.get("id") or "")},
                    raw_payload=payload,
                )
            )
        # 2. Lead-gen form / 3. Comment
        for change in entry.get("changes") or []:
            field = change.get("field")
            value = change.get("value") or {}
            if field == "leadgen":
                fields = _field_map(value.get("field_data") or [])
                contact, message = _from_field_map(fields)
                text_bits = [f"{k}: {v}" for k, v in fields.items()]
                leads.append(
                    NormalizedLead(
                        source=Source.INSTAGRAM,
                        source_event_id=f"ig:leadgen:{value.get('leadgen_id') or _stable_event_id('iglead', value)}",
                        received_at=_ts(value.get("created_time")),
                        contact=contact,
                        message_text="; ".join(text_bits) or message,
                        channel_meta={"kind": "lead_form", "form_id": value.get("form_id")},
                        raw_payload=payload,
                    )
                )
            elif field == "comments":
                text = value.get("text") or ""
                if not text:
                    continue
                sender = value.get("from") or {}
                leads.append(
                    NormalizedLead(
                        source=Source.INSTAGRAM,
                        source_event_id=f"ig:comment:{value.get('id') or _stable_event_id('igcomment', value)}",
                        received_at=_ts(value.get("created_time")),
                        contact=Contact(instagram_handle=sender.get("username") or sender.get("id")),
                        message_text=text,
                        channel_meta={"kind": "comment", "media_id": value.get("media_id")},
                        raw_payload=payload,
                    )
                )
    if not leads:
        raise PayloadError("instagram payload contained no recognisable lead event")
    return leads


_WEBSITE_ALIASES = {
    "name": ("name", "full_name", "fullname"),
    "email": ("email", "work_email", "email_address"),
    "phone": ("phone", "phone_number", "mobile"),
    "company": ("company", "organisation", "organization", "business"),
    "location": ("location", "city", "country"),
    "message": ("message", "project_details", "requirements", "how_can_we_help", "comment"),
}


def normalize_website(payload: dict) -> list[NormalizedLead]:
    if not isinstance(payload, dict):
        raise PayloadError("website payload must be an object")
    fields = payload.get("fields")
    if fields is None:
        # flat form body: everything that is not metadata is a field
        fields = {k: v for k, v in payload.items() if k not in {"event_id", "form_id", "submitted_at", "utm", "page"}}
    if not isinstance(fields, dict) or not fields:
        raise PayloadError("website payload has no fields")

    lower = {str(k).lower(): v for k, v in fields.items()}

    def pick(key: str) -> str | None:
        for alias in _WEBSITE_ALIASES[key]:
            if lower.get(alias) not in (None, ""):
                return str(lower[alias])
        return None

    contact = Contact(
        name=pick("name"),
        email=pick("email"),
        phone=pick("phone"),
        company=pick("company"),
        location=pick("location"),
    )
    message = pick("message") or ""
    event_id = payload.get("event_id") or _stable_event_id("web", payload)
    extras = "; ".join(f"{k}: {v}" for k, v in lower.items() if k not in sum(_WEBSITE_ALIASES.values(), ()))
    text = message if not extras else f"{message} [{extras}]".strip()
    return [
        NormalizedLead(
            source=Source.WEBSITE,
            source_event_id=f"web:{event_id}",
            received_at=payload.get("submitted_at") or _ts(None),
            contact=contact,
            message_text=text,
            channel_meta={"form_id": payload.get("form_id"), "utm": payload.get("utm") or {}},
            raw_payload=payload,
        )
    ]


def normalize(source: str, payload: dict) -> list[NormalizedLead]:
    source = (source or "").lower()
    if source in ("instagram", "ig"):
        return normalize_instagram(payload)
    if source in ("website", "web", "form"):
        return normalize_website(payload)
    raise PayloadError(f"unknown source {source!r}; expected 'instagram' or 'website'")
