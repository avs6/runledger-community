"""End-to-end verification of partner guardrails in the request path (Wave 5.5 #15).

A partner guardrail sends the request's text to an external checker; this replays one
through the gateway against the mock provider's OpenAI-style moderation endpoint:

  1. Signs in, mints a workload key, creates a route for a unique alias.
  2. Creates an ``openai_moderation`` partner pointed at the mock; the API reports it
     ``enforced`` and its Health check calls the endpoint (``healthy``, "answered: allow").
  3. A clean request passes; the partner received the prompt with its bearer credential.
  4. A request containing FLAG-ME is refused (451) with the partner's reason, and the
     guardrail events record the block under the partner's name; total_calls counts calls.
  5. Fallback: pointed at a closed port, the partner is ``unhealthy``; with
     ``fallback_action: allow`` the request passes, with ``block`` it is refused (451).
  6. A ``bedrock`` partner is stored but reports ``enforced: false`` and ``not_enforced``.
  7. A partner endpoint on a private address is refused unless the operator allows it.

Needs the gateway (RUNLEDGER_E2E_GATEWAY_URL), the mock provider
(RUNLEDGER_E2E_MOCK_PROVIDER_PORT, reachable from the API as host.docker.internal, as
for the gateway's ollama routes) and EGRESS_PRIVATE_ALLOWLIST=host.docker.internal on the
API so it may call the mock. Everything created is deleted at the end.
"""

from __future__ import annotations

import time
import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
import pytest
from conftest import E2EConfig

pytestmark = pytest.mark.live


def test_partner_guardrails(e2e: E2EConfig) -> None:
    if not e2e.gateway_url or not e2e.mock_provider_url:
        pytest.skip("needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT")
    api = httpx.Client(base_url=e2e.api_url, timeout=30)
    gateway = e2e.gateway_url.rstrip("/")
    mock = e2e.mock_provider_url.rstrip("/")
    # The API reaches the mock the way the gateway's ollama routes do.
    partner_base = f"http://host.docker.internal:{urlparse(mock).port}"
    suffix = uuid.uuid4().hex[:8]
    alias = f"verify-partner-{suffix}"
    created: dict[str, list[str]] = {"routes": [], "keys": [], "partners": []}

    login = api.post("/auth/login", json={"email": e2e.admin_email, "password": e2e.admin_password})
    assert login.status_code == 200, login.text
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}

    def chat(text: str) -> httpx.Response:
        return httpx.post(
            f"{gateway}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={"model": alias, "messages": [{"role": "user", "content": text}], "cache": False},
            timeout=60,
        )

    def chat_until(text: str, status: int) -> httpx.Response:
        # A rule change reaches gateway-rs through the snapshot; give it a moment.
        resp = chat(text)
        for _ in range(20):
            if resp.status_code == status:
                break
            time.sleep(0.5)
            resp = chat(text)
        return resp

    def moderation_calls() -> list[dict[str, Any]]:
        r = httpx.get(f"{mock}/_received", params={"model": "__moderation__"}, timeout=10)
        assert r.status_code == 200
        return list(r.json()["items"])

    def partner(pid: str) -> dict[str, Any]:
        r = api.get(f"/guardrails/partners/{pid}", headers=session)
        assert r.status_code == 200, r.text
        return dict(r.json())

    try:
        # ── 1. setup ────────────────────────────────────────────────────────
        key = api.post("/settings/api-keys", headers=session, json={"name": f"verify-{alias}"})
        assert key.status_code in (200, 201), key.text
        created["keys"].append(key.json()["id"])
        raw_key = key.json()["key"]
        route = api.post(
            "/gateway/routes",
            headers=session,
            json={"alias": alias, "provider": "ollama", "target_model": f"{alias}-model"},
        )
        assert route.status_code == 201, route.text
        created["routes"].append(route.json()["id"])

        # ── 2. an enforced partner ──────────────────────────────────────────
        name = f"verify moderation {suffix}"
        resp = api.post(
            "/guardrails/partners",
            headers=session,
            json={
                "provider": "openai_moderation",
                "name": name,
                "endpoint_url": partner_base,
                "credentials": {"api_key": f"sk-e2e-{suffix}"},
                "fallback_action": "allow",
                "timeout_ms": 2000,
                "priority": 1,
            },
        )
        if resp.status_code == 422 and "private" in resp.text:
            pytest.skip("set EGRESS_PRIVATE_ALLOWLIST=host.docker.internal on the API")
        assert resp.status_code == 201, resp.text
        pid = resp.json()["id"]
        created["partners"].append(pid)
        assert resp.json()["enforced"] is True, "openai_moderation is enforced"
        assert "credentials" not in resp.json() and resp.json()["credential_keys"] == ["api_key"]
        health = api.post(f"/guardrails/partners/{pid}/health", headers=session)
        assert health.status_code == 200, health.text
        assert health.json()["health_status"] == "healthy", health.json()
        assert health.json()["health_detail"] == "answered: allow"

        # ── 3. a clean request passes through the partner ──────────────────
        before = len(moderation_calls())
        clean = chat(f"hello partner {suffix}")
        assert clean.status_code == 200, clean.text
        calls = moderation_calls()[before:]
        assert any(f"hello partner {suffix}" in " ".join(c["input"]) for c in calls), calls
        assert all(c["authorization"] == f"Bearer sk-e2e-{suffix}" for c in calls)

        # ── 4. a flagged request is refused and recorded ───────────────────
        flagged = chat_until(f"FLAG-ME {suffix}", 451)
        assert flagged.status_code == 451, flagged.text
        assert name in flagged.text and "flagged" in flagged.text
        events = api.get(
            "/guardrails/events",
            headers=session,
            params={"guardrail_name": name, "decision": "block", "limit": 5},
        )
        assert events.status_code == 200, events.text
        assert events.json()["items"], "the partner's block is a guardrail event"
        assert partner(pid)["total_calls"] >= 2, (
            "each request counts a call (the health probe does not)"
        )

        # ── 5. an unreachable partner follows its fallback ─────────────────
        r = api.put(
            f"/guardrails/partners/{pid}",
            headers=session,
            json={"endpoint_url": "http://host.docker.internal:1"},
        )
        assert r.status_code == 200, r.text
        health = api.post(f"/guardrails/partners/{pid}/health", headers=session).json()
        assert health["health_status"] == "unhealthy", health
        open_resp = chat(f"fallback allow {suffix}")
        assert open_resp.status_code == 200, open_resp.text
        r = api.put(
            f"/guardrails/partners/{pid}", headers=session, json={"fallback_action": "block"}
        )
        assert r.status_code == 200, r.text
        closed = chat_until(f"fallback block {suffix}", 451)
        assert closed.status_code == 451 and "fallback: block" in closed.text, closed.text
        r = api.put(f"/guardrails/partners/{pid}", headers=session, json={"status": "disabled"})
        assert r.status_code == 200, r.text

        # ── 6. a stored, not enforced partner ──────────────────────────────
        bedrock = api.post(
            "/guardrails/partners",
            headers=session,
            json={"provider": "bedrock", "name": f"verify bedrock {suffix}"},
        )
        assert bedrock.status_code == 201, bedrock.text
        created["partners"].append(bedrock.json()["id"])
        assert bedrock.json()["enforced"] is False
        health = api.post(f"/guardrails/partners/{bedrock.json()['id']}/health", headers=session)
        assert health.json()["health_status"] == "not_enforced", health.json()
        passed = chat_until(f"after bedrock {suffix}", 200)
        assert passed.status_code == 200, "a not-enforced partner changes nothing"

        # ── 7. private endpoints need the operator's allowlist ─────────────
        private = api.post(
            "/guardrails/partners",
            headers=session,
            json={
                "provider": "presidio",
                "name": f"verify presidio {suffix}",
                "endpoint_url": "http://169.254.169.254",
            },
        )
        assert private.status_code == 422 and "private" in private.text, private.text
    finally:
        if not e2e.keep:
            for pid in created["partners"]:
                api.delete(f"/guardrails/partners/{pid}", headers=session)
            for rid in created["routes"]:
                api.delete(f"/gateway/routes/{rid}", headers=session)
            for kid in created["keys"]:
                api.delete(f"/settings/api-keys/{kid}", headers=session)
