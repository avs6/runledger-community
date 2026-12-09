"""End-to-end verification of Headroom compression through the gateway (W4-A).

Replays what an operator and an agent do, through the public API and gateway-rs, and
asserts every step:

  1. Signs in, mints a throwaway workload key, prices a unique model (so dollar savings
     are recorded) and creates two routes for it: one with the Context Compiler and
     Headroom in cache mode, one with no compiler at all.
  2. Route config: an unknown Headroom mode and an unknown compressor are refused (422).
  3. Savings applied and recorded: an agent turn carrying a large JSON tool result goes
     through the gateway; ``X-RunLedger-Decision`` reports ``headroom=applied/cache`` with
     the tokens saved, the provider receives the smaller prompt, and the request row (list
     and detail) records status, mode, tokens before / after / saved and dollars saved.
  4. Cache mode keeps a byte-stable prefix: the next turn of the same session resends
     the client's full history plus a new tool round; what reaches the provider starts
     with exactly the bytes forwarded last turn, and the new tool output is compressed.
  5. Override header: ``X-RunLedger-Headroom: off`` forwards the messages untouched and
     reports ``headroom=skipped``; ``token`` turns Headroom on for one request on the route
     without a compiler; an invalid value is refused (400).
  6. Fail-open: an input Headroom would stall on (a 50 KB run of one character; the spike
     measured 18 s) is answered promptly with the message forwarded unchanged and the
     reason in the decision.
  7. The savings simulator's Headroom lever projects from the savings just recorded (the
     old ``enable_compression`` name gives the same result), and the policy simulator
     accepts the lever.

Needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT (the ``ollama``
provider pointed at tests/e2e/helpers/mock_openai_provider.py, which reports what it
received), and a context-compiler with headroom-ai installed behind the API
(CONTEXT_COMPILER_SVC_URL) with Redis and SECRETS_MASTER_KEY for cache mode.
Everything created is deleted at the end (RUNLEDGER_E2E_KEEP=1 keeps it).
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

pytestmark = pytest.mark.live


def _tool_json(n: int, tag: str) -> str:
    return json.dumps(
        [
            {
                "id": i,
                "status": "error" if i % 11 == 0 else "ok",
                "order": f"ORD-{tag}-{i:05d}",
                "region": "eu-west-1",
                "message": "shipped on time" if i % 11 else "carrier rejected the parcel",
            }
            for i in range(n)
        ]
    )


def _agent_turn(messages: list[dict[str, Any]], call_id: str, payload: str) -> list[dict[str, Any]]:
    return [
        *messages,
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "list_orders", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": call_id, "content": payload},
    ]


def _norm(messages: list[dict[str, Any]]) -> str:
    """The gateway forwards a null ``content`` as "" and drops other null fields (as it
    does without Headroom); compare everything else exactly."""

    def strip(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                k: strip(v)
                for k, v in node.items()
                if v is not None and not (k == "content" and v == "")
            }
        if isinstance(node, list):
            return [strip(v) for v in node]
        return node

    return json.dumps(strip(messages), sort_keys=True)


def _decision(resp: httpx.Response) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in (resp.headers.get("x-runledger-decision") or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key:
            out[key] = value
    return out


def test_headroom(e2e: E2EConfig) -> None:
    if not e2e.gateway_url or not e2e.mock_provider_url:
        pytest.skip("needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT")
    api = httpx.Client(base_url=e2e.api_url, timeout=30)
    gateway = e2e.gateway_url.rstrip("/")
    mock = e2e.mock_provider_url.rstrip("/")
    suffix = uuid.uuid4().hex[:8]
    model = f"verify-headroom-model-{suffix}"
    alias = f"verify-headroom-{suffix}"
    plain_alias = f"verify-headroom-plain-{suffix}"
    created: dict[str, list[str]] = {"routes": [], "pricing": [], "keys": []}

    login = api.post("/auth/login", json={"email": e2e.admin_email, "password": e2e.admin_password})
    assert login.status_code == 200, login.text
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}

    def received() -> list[dict[str, Any]]:
        r = httpx.get(f"{mock}/_received", params={"model": model}, timeout=10)
        assert r.status_code == 200, "the mock provider reports what it received"
        return list(r.json()["items"])

    def chat(
        messages: list[dict[str, Any]],
        *,
        route_alias: str = alias,
        session_id: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        body: dict[str, Any] = {"model": route_alias, "messages": messages, "cache": False}
        if session_id:
            body["metadata"] = {"session_id": session_id}
        return httpx.post(
            f"{gateway}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {raw_key}", **(headers or {})},
            json=body,
            timeout=60,
        )

    def latest_request(route_alias: str, want: int) -> list[dict[str, Any]]:
        for _ in range(20):
            r = api.get(
                "/gateway/requests", params={"alias": route_alias, "limit": 10}, headers=session
            )
            assert r.status_code == 200, r.text
            items = r.json()["items"]
            if len(items) >= want:
                return items
            time.sleep(0.5)
        raise AssertionError(f"expected {want} recorded request(s) for {route_alias}")

    try:
        # ── 1. setup ────────────────────────────────────────────────────────
        key = api.post("/settings/api-keys", headers=session, json={"name": f"verify-{alias}"})
        assert key.status_code in (200, 201), key.text
        created["keys"].append(key.json()["id"])
        raw_key = key.json()["key"]

        price = api.post(
            "/providers/pricing",
            headers=session,
            json={
                "provider": "ollama",
                "model": model,
                "input_cost_per_1m": 1000,
                "output_cost_per_1m": 1000,
            },
        )
        assert price.status_code == 201, price.text
        created["pricing"].append(price.json()["id"])

        headroom_cfg = {
            "token_threshold": 0,
            # Only Headroom: keeps what reaches the provider attributable to it.
            "stages": {"tools": False, "dedup": False, "rerank": False, "compaction": False},
            "headroom": {"enabled": True, "mode": "cache", "kompress": False, "min_tokens": 0},
        }

        # ── 2. route config validation ──────────────────────────────────────
        for bad in ({"mode": "turbo"}, {"compressors": ["nope"]}):
            r = api.post(
                "/gateway/routes",
                headers=session,
                json={
                    "alias": f"{alias}-bad",
                    "provider": "ollama",
                    "target_model": model,
                    "context_compiler_enabled": True,
                    "context_compiler_config": {"headroom": bad},
                },
            )
            assert r.status_code == 422, f"bad headroom config {bad} refused: {r.status_code}"

        route = api.post(
            "/gateway/routes",
            headers=session,
            json={
                "alias": alias,
                "provider": "ollama",
                "target_model": model,
                "context_compiler_enabled": True,
                "context_compiler_config": headroom_cfg,
            },
        )
        assert route.status_code == 201, route.text
        created["routes"].append(route.json()["id"])
        assert route.json()["context_compiler_config"]["headroom"]["mode"] == "cache"

        plain = api.post(
            "/gateway/routes",
            headers=session,
            json={"alias": plain_alias, "provider": "ollama", "target_model": model},
        )
        assert plain.status_code == 201, plain.text
        created["routes"].append(plain.json()["id"])

        # ── 3. savings applied and recorded ─────────────────────────────────
        conv = f"verify-session-{suffix}"
        base = [
            {"role": "system", "content": "You are an order-support agent."},
            {"role": "user", "content": "Which orders failed, and why?"},
        ]
        turn1 = _agent_turn(base, "call_1", _tool_json(300, "a"))
        r1 = chat(turn1, session_id=conv)
        assert r1.status_code == 200, r1.text
        d1 = _decision(r1)
        assert d1.get("headroom") == "applied/cache", d1
        saved1 = int(d1.get("headroom_saved") or 0)
        assert saved1 > 0, d1
        assert float(d1.get("headroom_saved_usd") or 0) > 0, d1

        forwarded1 = received()[-1]["messages"]
        assert len(forwarded1) == len(turn1)
        assert len(json.dumps(forwarded1)) < len(json.dumps(turn1)), "the provider got less"
        assert forwarded1[:2] == base, "the system prompt and question are untouched"

        row = latest_request(alias, 1)[0]
        assert row["headroom_status"] == "applied"
        assert row["headroom_mode"] == "cache"
        assert row["headroom_tokens_saved"] == saved1
        assert row["headroom_tokens_before"] - row["headroom_tokens_after"] == saved1
        assert float(row["headroom_cost_saved_usd"]) > 0
        detail = api.get(f"/gateway/requests/{row['id']}", headers=session)
        assert detail.status_code == 200, detail.text
        assert detail.json()["headroom_tokens_saved"] == saved1
        decision = (detail.json()["config_fingerprint"] or {}).get("headroom")
        assert decision == "cache", "the optimization fingerprint names the headroom mode"

        # ── 4. cache mode: byte-stable prefix across turns ──────────────────
        turn2 = _agent_turn(turn1, "call_2", _tool_json(300, "b"))
        r2 = chat(turn2, session_id=conv)
        assert r2.status_code == 200, r2.text
        d2 = _decision(r2)
        assert d2.get("headroom") == "applied/cache", d2
        forwarded2 = received()[-1]["messages"]
        assert json.dumps(forwarded2[: len(forwarded1)]) == json.dumps(forwarded1), (
            "turn 2 resends turn 1's forwarded bytes unchanged"
        )
        assert len(json.dumps(forwarded2[-1])) < len(json.dumps(turn2[-1])), (
            "the new tool output is compressed"
        )
        turn3 = _agent_turn(turn2, "call_3", _tool_json(300, "c"))
        r3 = chat(turn3, session_id=conv)
        assert r3.status_code == 200, r3.text
        forwarded3 = received()[-1]["messages"]
        assert json.dumps(forwarded3[: len(forwarded2)]) == json.dumps(forwarded2)

        # ── 5. the per-request override ─────────────────────────────────────
        off = chat(turn1, headers={"X-RunLedger-Headroom": "off"})
        assert off.status_code == 200, off.text
        assert _decision(off).get("headroom") == "skipped", _decision(off)
        assert _norm(received()[-1]["messages"]) == _norm(turn1), "forwarded as sent"

        token = chat(turn1, route_alias=plain_alias, headers={"X-RunLedger-Headroom": "token"})
        assert token.status_code == 200, token.text
        dt = _decision(token)
        assert dt.get("headroom") == "applied/token", dt
        assert int(dt.get("headroom_saved") or 0) > 0
        assert latest_request(plain_alias, 1)[0]["headroom_mode"] == "token"

        bad = chat(turn1, headers={"X-RunLedger-Headroom": "turbo"})
        assert bad.status_code == 400, bad.text

        # ── 6. fail-open on input Headroom would stall on ───────────────────
        stall = [*base, {"role": "user", "content": "x" * 50_000}]
        started = time.perf_counter()
        r6 = chat(stall, headers={"X-RunLedger-Headroom": "token"})
        elapsed = time.perf_counter() - started
        assert r6.status_code == 200, r6.text
        assert elapsed < 10, f"answered in {elapsed:.1f}s (compress() alone would take ~18 s)"
        assert received()[-1]["messages"][-1]["content"] == "x" * 50_000, "forwarded unchanged"
        row6 = latest_request(alias, 1)[0]
        assert row6["headroom_status"] in ("skipped", "failed_open"), row6
        assert "input_gate" in (row6["headroom_reason"] or ""), row6

        # ── 7. the savings simulator projects from recorded Headroom savings ──
        sims = []
        for flag in ("enable_headroom", "enable_compression"):  # the old name still works
            sim = api.post("/analytics/simulate-optimization", headers=session, json={flag: True})
            assert sim.status_code == 200, sim.text
            sims.append(sim.json())
            impact = next(
                (i for i in sim.json()["impacts"] if i["label"].startswith("Headroom")), None
            )
            assert impact is not None, f"{flag}: a Headroom impact row"
            assert "requests Headroom evaluated" in impact["projected_value"], impact
            assert float(impact["delta_pct"]) < 0, f"{flag}: the recorded saving is projected"
        assert sims[0]["impacts"] == sims[1]["impacts"], "both names are the same lever"
        finops = api.post(
            "/policies/simulate-finops", headers=session, json={"enable_headroom": True}
        )
        assert finops.status_code == 200, finops.text
    finally:
        if not e2e.keep:
            for route_id in created["routes"]:
                api.delete(f"/gateway/routes/{route_id}", headers=session)
            for price_id in created["pricing"]:
                api.delete(f"/providers/pricing/{price_id}", headers=session)
            for key_id in created["keys"]:
                api.delete(f"/settings/api-keys/{key_id}", headers=session)
