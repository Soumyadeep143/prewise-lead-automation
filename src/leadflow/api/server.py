"""Webhook receiver: the entry point a real Instagram webhook or form post hits.

Stdlib only, so `python -m leadflow.api` runs anywhere with no framework. Two
things it does that matter: it verifies an HMAC signature over the raw body
before parsing, and it relies on the pipeline's idempotency so a retried webhook
(Meta retries aggressively) cannot create a second lead or a second message.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from ..config import Settings
from ..normalize import PayloadError
from ..pipeline import Pipeline

MAX_BODY = 1_000_000


def _signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not secret:
        return True
    if not header:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    provided = header.split("=", 1)[-1].strip()
    return hmac.compare_digest(expected, provided)


class Handler(BaseHTTPRequestHandler):
    pipeline: Pipeline
    settings: Settings

    def log_message(self, fmt: str, *args) -> None:
        return

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/healthz", "/health"):
            return self._json(200, {"status": "ok", "prompt_pack": self.pipeline.pack.version})
        if path == "/review/queue":
            queue = self.pipeline.store.review_queue()
            return self._json(200, {"count": len(queue), "items": queue})
        if path.startswith("/leads/"):
            lead_id = path.split("/", 2)[2]
            lead = self.pipeline.store.get_lead(lead_id)
            if not lead:
                return self._json(404, {"error": "no such lead"})
            return self._json(200, {
                "lead": lead,
                "activity": self.pipeline.store.activities(lead_id),
                "messages": self.pipeline.store.messages(lead_id),
            })
        return self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        source = {"instagram": "instagram", "website": "website"}.get(path.rstrip("/").split("/")[-1])
        if not path.startswith("/webhooks/") or source is None:
            return self._json(404, {"error": "unknown webhook path"})
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._json(413, {"error": "payload too large"})
        raw = self.rfile.read(length)
        if not _signature_ok(self.settings.webhook_secret, raw, self.headers.get("X-Leadflow-Signature")):
            return self._json(401, {"error": "bad signature"})
        try:
            payload = json.loads(raw.decode() or "{}")
        except json.JSONDecodeError:
            return self._json(400, {"error": "body is not JSON"})
        try:
            results = self.pipeline.process_payload(source, payload)
        except PayloadError as exc:
            return self._json(422, {"error": str(exc)})
        return self._json(200, {"processed": len(results), "results": [r.model_dump() for r in results]})


def make_server(host: str = "127.0.0.1", port: int = 8080, pipeline: Pipeline | None = None) -> ThreadingHTTPServer:
    pipeline = pipeline or Pipeline.build()
    handler = type("BoundHandler", (Handler,), {"pipeline": pipeline, "settings": pipeline.settings})
    return ThreadingHTTPServer((host, port), handler)
