"""Identity resolution: the same person from two channels becomes one lead.

Keys are exact-match and cheap to index. The name+company key is deliberately
conservative (both parts required, tokens sorted, stopwords dropped) because a
false merge is worse than a missed merge: a missed merge creates a duplicate a
human can fix, a false merge loses a lead's history.
"""

from __future__ import annotations

import re

from .models import NormalizedLead

_STOPWORDS = {"the", "and", "of", "ltd", "limited", "pvt", "private", "inc", "llp", "co", "company", "solutions", "services"}


def _norm_tokens(value: str) -> str:
    tokens = [t for t in re.split(r"[^a-z0-9]+", value.lower()) if t and t not in _STOPWORDS]
    return " ".join(sorted(tokens))


def phone_key(phone: str | None) -> str | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 8:
        return None
    return digits[-10:]


def identity_keys(lead: NormalizedLead) -> list[str]:
    c = lead.contact
    keys: list[str] = []
    if c.email:
        keys.append(f"email:{c.email.strip().lower()}")
    pk = phone_key(c.phone)
    if pk:
        keys.append(f"phone:{pk}")
    if c.instagram_handle:
        keys.append(f"ig:{str(c.instagram_handle).strip().lower()}")
    if c.name and c.company:
        keys.append(f"nameco:{_norm_tokens(c.name)}|{_norm_tokens(c.company)}")
    return keys


def find_duplicate(store, lead: NormalizedLead) -> str | None:
    return store.find_by_identity(identity_keys(lead))


def register_identities(store, lead_id: str, lead: NormalizedLead) -> list[str]:
    keys = identity_keys(lead)
    for key in keys:
        store.add_identity(key, lead_id, key.split(":", 1)[0])
    return keys
