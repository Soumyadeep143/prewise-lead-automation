"""Webhook tests: signature verification, idempotent replay, review queue."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import urllib.error
import urllib.request

from conftest import website_payload

from leadflow.api.server import make_server


def _post(server, path: str, body: bytes, secret: str | None = "test-secret"):
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers["X-Leadflow-Signature"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}", data=body, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def _get(server, path: str):
    with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}{path}", timeout=5) as response:
        return response.status, json.loads(response.read())


def test_webhook_requires_a_valid_signature(pipeline):
    server = make_server(port=0, pipeline=pipeline)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps(website_payload(message="We need a website. Budget 1 lakh, this month.")).encode()
        status, _ = _post(server, "/webhooks/website", body, secret="wrong-secret")
        assert status == 401
        status, payload = _post(server, "/webhooks/website", body)
        assert status == 200 and payload["processed"] == 1
        # A retried webhook must not create a second lead.
        status, payload = _post(server, "/webhooks/website", body)
        assert status == 200
        assert payload["results"][0]["idempotent_replay"] is True
        status, queue = _get(server, "/review/queue")
        assert status == 200 and "count" in queue
        status, health = _get(server, "/healthz")
        assert health["status"] == "ok"
    finally:
        server.shutdown()
        server.server_close()
