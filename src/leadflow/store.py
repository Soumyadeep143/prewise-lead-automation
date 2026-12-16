"""SQLite CRM: leads, identities, activity history, messages, audit log, error queue.

Why SQLite: a reviewer can clone the repo and run everything with no accounts,
no keys and no network. The schema is written so swapping in Postgres/Supabase
is a connection-string change, not a rewrite (no SQLite-only types, no triggers).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .guardrails import mask_pii
from .models import LeadStatus, NormalizedLead, Qualification, Scoring, utcnow
from .status import assert_transition

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    lead_id         TEXT PRIMARY KEY,
    status          TEXT NOT NULL,
    source_first    TEXT NOT NULL,
    sources_seen    TEXT NOT NULL DEFAULT '[]',
    name            TEXT,
    email           TEXT,
    phone           TEXT,
    instagram_handle TEXT,
    company         TEXT,
    location        TEXT,
    need            TEXT,
    budget_amount   REAL,
    currency        TEXT,
    budget_band     TEXT,
    timeline        TEXT,
    decision_maker  INTEGER,
    score           TEXT,
    score_reason    TEXT,
    confidence      REAL,
    owner           TEXT,
    opted_out       INTEGER NOT NULL DEFAULT 0,
    messages_sent   INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS identities (
    key       TEXT PRIMARY KEY,
    lead_id   TEXT NOT NULL,
    kind      TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_identities_lead ON identities(lead_id);
CREATE TABLE IF NOT EXISTS activities (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id   TEXT NOT NULL,
    ts        TEXT NOT NULL,
    kind      TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_activities_lead ON activities(lead_id, id);
CREATE TABLE IF NOT EXISTS messages (
    message_id  TEXT PRIMARY KEY,
    lead_id     TEXT NOT NULL,
    ts          TEXT NOT NULL,
    channel     TEXT NOT NULL,
    template_id TEXT,
    body        TEXT NOT NULL,
    status      TEXT NOT NULL,
    dedupe_key  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS handovers (
    handover_id TEXT PRIMARY KEY,
    lead_id     TEXT NOT NULL,
    ts          TEXT NOT NULL,
    reason      TEXT NOT NULL,
    priority    TEXT NOT NULL,
    suggested_next_step TEXT,
    status      TEXT NOT NULL DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS audit_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id        TEXT,
    ts             TEXT NOT NULL,
    stage          TEXT NOT NULL,
    model          TEXT,
    prompt_version TEXT,
    input_masked   TEXT,
    output_json    TEXT,
    decision       TEXT,
    action         TEXT,
    latency_ms     REAL,
    prompt_tokens  INTEGER,
    completion_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS idx_audit_lead ON audit_log(lead_id, id);
CREATE TABLE IF NOT EXISTS error_queue (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id     TEXT,
    ts          TEXT NOT NULL,
    stage       TEXT NOT NULL,
    error_class TEXT NOT NULL,
    payload_masked TEXT NOT NULL,
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT,
    resolved    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS idempotency (
    key        TEXT PRIMARY KEY,
    lead_id    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS processed_events (
    source_event_id TEXT PRIMARY KEY,
    lead_id         TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
"""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class Store:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._memory_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            # The webhook server is threaded, so the shared in-memory database has
            # to be usable from more than one thread. Each call still commits
            # before returning, so statements do not interleave mid-transaction.
            self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
            self._memory_conn.executescript(SCHEMA)
        else:
            with self.conn() as c:
                c.executescript(SCHEMA)

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        if self._memory_conn is not None:
            yield self._memory_conn
            self._memory_conn.commit()
            return
        c = sqlite3.connect(self.db_path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---------------------------------------------------------------- leads
    def create_lead(self, lead: NormalizedLead, owner: str) -> str:
        lead_id = lead.lead_id or new_id("lead")
        now = utcnow()
        with self.conn() as c:
            c.execute(
                """INSERT INTO leads (lead_id, status, source_first, sources_seen, name, email, phone,
                       instagram_handle, company, location, owner, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    lead_id,
                    LeadStatus.NEW.value,
                    lead.source.value,
                    json.dumps([lead.source.value]),
                    lead.contact.name,
                    lead.contact.email,
                    lead.contact.phone,
                    lead.contact.instagram_handle,
                    lead.contact.company,
                    lead.contact.location,
                    owner,
                    now,
                    now,
                ),
            )
        return lead_id

    def get_lead(self, lead_id: str) -> dict[str, Any] | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM leads WHERE lead_id=?", (lead_id,)).fetchone()
        return dict(row) if row else None

    def update_lead(self, lead_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utcnow()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.conn() as c:
            c.execute(f"UPDATE leads SET {cols} WHERE lead_id=?", (*fields.values(), lead_id))

    def set_status(self, lead_id: str, target: LeadStatus) -> LeadStatus:
        lead = self.get_lead(lead_id)
        if lead is None:
            raise KeyError(lead_id)
        current = LeadStatus(lead["status"])
        if current == target:
            return current
        assert_transition(current, target)
        self.update_lead(lead_id, status=target.value)
        return target

    def note_source(self, lead_id: str, source: str) -> None:
        lead = self.get_lead(lead_id) or {}
        seen = json.loads(lead.get("sources_seen") or "[]")
        if source not in seen:
            seen.append(source)
            self.update_lead(lead_id, sources_seen=json.dumps(seen))

    # ----------------------------------------------------------- identities
    def add_identity(self, key: str, lead_id: str, kind: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO identities (key, lead_id, kind, created_at) VALUES (?,?,?,?)",
                (key, lead_id, kind, utcnow()),
            )

    def find_by_identity(self, keys: list[str]) -> str | None:
        if not keys:
            return None
        placeholders = ",".join("?" for _ in keys)
        with self.conn() as c:
            row = c.execute(
                f"SELECT lead_id, COUNT(*) n FROM identities WHERE key IN ({placeholders}) GROUP BY lead_id ORDER BY n DESC LIMIT 1",
                tuple(keys),
            ).fetchone()
        return row["lead_id"] if row else None

    def identities_for(self, lead_id: str) -> list[str]:
        with self.conn() as c:
            rows = c.execute("SELECT key FROM identities WHERE lead_id=?", (lead_id,)).fetchall()
        return [r["key"] for r in rows]

    # ----------------------------------------------------------- activities
    def add_activity(self, lead_id: str, kind: str, detail: dict | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO activities (lead_id, ts, kind, detail) VALUES (?,?,?,?)",
                (lead_id, utcnow(), kind, json.dumps(detail or {}, default=str)),
            )

    def activities(self, lead_id: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT ts, kind, detail FROM activities WHERE lead_id=? ORDER BY id", (lead_id,)
            ).fetchall()
        return [dict(r) | {"detail": json.loads(r["detail"])} for r in rows]

    # ------------------------------------------------------------- messages
    def add_message(
        self, lead_id: str, channel: str, body: str, template_id: str | None, dedupe_key: str, status: str = "sent"
    ) -> str | None:
        """Returns the message id, or None when dedupe_key already exists (idempotent)."""
        message_id = new_id("msg")
        try:
            with self.conn() as c:
                c.execute(
                    """INSERT INTO messages (message_id, lead_id, ts, channel, template_id, body, status, dedupe_key)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (message_id, lead_id, utcnow(), channel, template_id, body, status, dedupe_key),
                )
                c.execute("UPDATE leads SET messages_sent = messages_sent + 1 WHERE lead_id=?", (lead_id,))
        except sqlite3.IntegrityError:
            return None
        return message_id

    def messages(self, lead_id: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM messages WHERE lead_id=? ORDER BY ts", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ handovers
    def add_handover(
        self, lead_id: str, reason: str, priority: str = "normal", suggested_next_step: str | None = None
    ) -> str:
        handover_id = new_id("hand")
        with self.conn() as c:
            c.execute(
                """INSERT INTO handovers (handover_id, lead_id, ts, reason, priority, suggested_next_step)
                   VALUES (?,?,?,?,?,?)""",
                (handover_id, lead_id, utcnow(), reason, priority, suggested_next_step),
            )
        return handover_id

    def review_queue(self) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                """SELECT h.*, l.name, l.company, l.score, l.confidence, l.need
                   FROM handovers h JOIN leads l ON l.lead_id = h.lead_id
                   WHERE h.status='open' ORDER BY CASE h.priority WHEN 'high' THEN 0 ELSE 1 END, h.ts"""
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- audit
    def log_audit(
        self,
        lead_id: str | None,
        stage: str,
        *,
        model: str | None = None,
        prompt_version: str | None = None,
        input_text: str | None = None,
        output: Any = None,
        decision: str | None = None,
        action: str | None = None,
        latency_ms: float | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        with self.conn() as c:
            c.execute(
                """INSERT INTO audit_log (lead_id, ts, stage, model, prompt_version, input_masked, output_json,
                       decision, action, latency_ms, prompt_tokens, completion_tokens)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    lead_id,
                    utcnow(),
                    stage,
                    model,
                    prompt_version,
                    mask_pii(input_text or ""),
                    json.dumps(output, default=str) if output is not None else None,
                    decision,
                    action,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                ),
            )

    def audit(self, lead_id: str) -> list[dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM audit_log WHERE lead_id=? ORDER BY id", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------- error queue
    def enqueue_error(self, lead_id: str | None, stage: str, error_class: str, payload: dict, retry_in_s: int = 60) -> int:
        next_retry = (datetime.now(timezone.utc) + timedelta(seconds=retry_in_s)).isoformat(timespec="seconds")
        with self.conn() as c:
            cur = c.execute(
                """INSERT INTO error_queue (lead_id, ts, stage, error_class, payload_masked, next_retry_at)
                   VALUES (?,?,?,?,?,?)""",
                (lead_id, utcnow(), stage, error_class, mask_pii(json.dumps(payload, default=str)), next_retry),
            )
            return int(cur.lastrowid or 0)

    def error_queue(self, include_resolved: bool = False) -> list[dict[str, Any]]:
        q = "SELECT * FROM error_queue" + ("" if include_resolved else " WHERE resolved=0")
        with self.conn() as c:
            return [dict(r) for r in c.execute(q + " ORDER BY id").fetchall()]

    def resolve_error(self, error_id: int) -> None:
        with self.conn() as c:
            c.execute("UPDATE error_queue SET resolved=1 WHERE id=?", (error_id,))

    # ----------------------------------------------------------- idempotency
    def seen_event(self, source_event_id: str) -> str | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT lead_id FROM processed_events WHERE source_event_id=?", (source_event_id,)
            ).fetchone()
        return row["lead_id"] if row else None

    def mark_event(self, source_event_id: str, lead_id: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO processed_events (source_event_id, lead_id, created_at) VALUES (?,?,?)",
                (source_event_id, lead_id, utcnow()),
            )

    def claim_idempotency(self, key: str, lead_id: str) -> bool:
        try:
            with self.conn() as c:
                c.execute(
                    "INSERT INTO idempotency (key, lead_id, created_at) VALUES (?,?,?)",
                    (key, lead_id, utcnow()),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    # --------------------------------------------------------------- helper
    def save_qualification(self, lead_id: str, q: Qualification) -> None:
        self.update_lead(
            lead_id,
            need=q.need,
            budget_amount=q.budget_amount,
            currency=q.currency,
            budget_band=q.budget_band,
            timeline=q.timeline,
            decision_maker=None if q.decision_maker is None else int(q.decision_maker),
            company=q.company,
            location=q.location,
        )

    def save_score(self, lead_id: str, s: Scoring) -> None:
        self.update_lead(lead_id, score=s.score, score_reason=s.reason, confidence=s.confidence)
