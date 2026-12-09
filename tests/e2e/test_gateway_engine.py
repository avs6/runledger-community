"""
Verify the gateway decision engine (W5-B) end to end, live.

Talks to a running stack (API, gateway-rs built from this tree, Redis) over HTTP, the way
an operator rolls the Rust engine out: python → shadow → rust → python (rollback).

  1. A throwaway org is created with the admin secret; its admin signs in, creates an API
     key, a route on the ``ollama`` provider and a builtin guardrail filter.
  2. ``GET /gateway/engine`` starts on ``python`` with no evidence; ``PUT`` to ``rust``
     without evidence is refused (409); ``PUT`` to ``shadow`` is accepted and audited.
  3. The switch reaches gateway-rs through the rule snapshot (the operator view shows the
     new engine within a few seconds).
  4. In shadow, real gateway calls (an allowed call when the mock provider answers, a 451
     guardrail block, a 502 for an alias with no route) are served by Python and compared:
     the workspace's stats show compared requests, no mismatch, decision-time samples.
  5. ``PUT`` to ``rust`` now succeeds without ``force``. Calls are decided by gateway-rs
     (``rust_served`` grows) with the same answers; the guardrail block is still recorded as
     a guardrail event (the decision record).
  6. Rollback: ``PUT`` to ``python``; further calls no longer count as Rust-served.
  7. System Status shows the engine rollout card's numbers.

The org (keys, route, guardrail, snapshot) is deleted at the end unless RUNLEDGER_E2E_KEEP=1.
Gateway steps need RUNLEDGER_E2E_GATEWAY_URL; the allowed call needs the mock provider
(RUNLEDGER_E2E_MOCK_PROVIDER_PORT, with the gateway's OLLAMA_BASE_URL pointing at it).
"""

from __future__ import annotations

import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

FINANCIAL = "Should I invest in this? I want financial advice."


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def __call__(self, ok: bool, label: str, detail: Any = "") -> bool:
        if ok:
            self.passed += 1
            print(f"  ✓ {label}")
        else:
            self.failures.append(label)
            print(f"  ✗ {label} {detail}")
        return ok


def _wait(fn: Callable[[], Any], ok: Callable[[Any], bool], seconds: float = 10) -> Any:
    deadline = time.monotonic() + seconds
    value = fn()
    while not ok(value) and time.monotonic() < deadline:
        time.sleep(0.25)
        value = fn()
    return value


def run(cfg: E2EConfig, platform_token: str) -> Check:
    check = Check()
    api = httpx.Client(base_url=cfg.api_url, timeout=30)
    admin = {"x-admin-secret": cfg.admin_secret}
    suffix = uuid.uuid4().hex[:8]
    email, password = f"w5b-{suffix}@verify.test", f"pw-{uuid.uuid4().hex}"
    alias = f"verify-engine-{suffix}"
    tenant_id: str | None = None
    try:
        print("\n→ throwaway org, key, route, guardrail")
        resp = api.post(
            "/admin/tenants",
            headers=admin,
            json={"name": f"w5b verify {suffix}", "admin_email": email, "admin_password": password},
        )
        if not check(resp.status_code == 201, "org created", resp.text[:200]):
            return check
        tenant_id = resp.json()["id"]
        login = api.post("/auth/login", json={"email": email, "password": password}).json()
        session = {"Authorization": f"Bearer {login['api_key']}"}
        key = api.post("/settings/api-keys", headers=session, json={"name": f"engine-{suffix}"})
        check(key.status_code in (200, 201), "API key created", key.text[:200])
        raw_key = key.json()["key"]
        route = api.post(
            "/gateway/routes",
            headers=session,
            json={
                "alias": alias,
                "provider": "ollama",
                "target_model": f"verify-engine-model-{suffix}",
            },
        )
        check(route.status_code == 201, "route created", route.text[:200])
        rule = api.post(
            "/guardrails",
            headers=session,
            json={
                "name": f"fin-{suffix}",
                "rule_type": "builtin_filter",
                "template_id": "denied_financial_advice",
                "mode": "pre_call",
                "severity": "high",
            },
        )
        check(rule.status_code in (200, 201), "builtin guardrail filter created", rule.text[:200])

        print("\n→ the switch")
        state = api.get("/gateway/engine", headers=session)
        body = state.json()
        check(
            state.status_code == 200 and body["engine"] == "python",
            "a new workspace runs the python engine",
            state.text[:200],
        )
        check(
            body["engines"] == ["python", "shadow", "rust"]
            and body["stats"]["ready_for_rust"] is False,
            "no shadow evidence yet",
            body.get("stats"),
        )
        resp = api.put("/gateway/engine", headers=session, json={"engine": "rust"})
        check(
            resp.status_code == 409 and "shadow" in resp.json().get("detail", ""),
            "switching to rust without shadow evidence is refused (409)",
            resp.text[:200],
        )
        resp = api.put("/gateway/engine", headers=session, json={"engine": "bogus"})
        check(resp.status_code == 422, "an unknown engine is refused (422)", resp.status_code)
        resp = api.put("/gateway/engine", headers=session, json={"engine": "shadow"})
        check(
            resp.status_code == 200 and resp.json()["engine"] == "shadow",
            "switched to shadow",
            resp.text[:200],
        )
        events = api.get("/audit/events?action=gateway_engine.updated&limit=10", headers=session)
        check(
            any(
                e.get("action") == "gateway_engine.updated" for e in events.json().get("items", [])
            ),
            "the switch is audited (gateway_engine.updated)",
            events.text[:200],
        )

        def snapshot_engine() -> str | None:
            doc = api.get("/gateway/runtime/snapshot", headers=session)
            if doc.status_code != 200:
                return None
            return (doc.json().get("snapshot") or {}).get("workspace", {}).get("decision_engine")

        check(
            _wait(snapshot_engine, lambda v: v == "shadow") == "shadow",
            "the rule snapshot carries the new engine",
            snapshot_engine(),
        )

        if not cfg.gateway_url:
            print("\n→ gateway calls skipped (set RUNLEDGER_E2E_GATEWAY_URL)")
            return check
        gateway = httpx.Client(base_url=cfg.gateway_url, timeout=60)

        def chat(model: str, content: str = "ping", key: str = raw_key) -> httpx.Response:
            return gateway.post(
                "/gateway/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": content}],
                    "cache": False,
                },
            )

        def stats() -> dict[str, Any]:
            return api.get("/gateway/engine", headers=session).json()["stats"]["window"]

        def calls(label: str) -> dict[str, httpx.Response]:
            out = {
                "block": chat(alias, FINANCIAL),
                "no_route": chat(f"{alias}-none"),
                "bad_key": chat(alias, key=f"rl_live_bogus{suffix}"),
            }
            check(
                out["block"].status_code == 451
                and "Denied Financial Advice" in out["block"].json().get("detail", ""),
                f"{label}: the guardrail blocks (451)",
                out["block"].text[:200],
            )
            check(
                out["no_route"].status_code == 502
                and out["no_route"].json().get("detail")
                == f"No active gateway routes configured for alias '{alias}-none'",
                f"{label}: an alias with no route is refused (502)",
                out["no_route"].text[:200],
            )
            check(
                out["bad_key"].status_code == 401,
                f"{label}: an unknown key is refused (401)",
                out["bad_key"].status_code,
            )
            if cfg.mock_provider_url:
                ok = chat(alias)
                out["ok"] = ok
                check(
                    ok.status_code == 200 and "x-runledger-decision" in ok.headers,
                    f"{label}: an allowed call is answered with its decision header",
                    f"{ok.status_code} {ok.text[:200]}",
                )
            return out

        print("\n→ shadow: Python serves, Rust is compared")
        # Warm the snapshot cache (a missing-snapshot fallback asks the API to publish).
        _wait(lambda: chat(f"{alias}-none"), lambda r: r.status_code == 502, 5)
        before = stats()
        shadow_calls = calls("shadow")
        expected = before["shadow_compared"] + 1 + (1 if "ok" in shadow_calls else 0)
        after = _wait(stats, lambda s: s["shadow_compared"] >= expected)
        check(
            after["shadow_compared"] >= expected,
            "shadow requests are compared",
            {"before": before, "after": after},
        )
        check(after["shadow_mismatches"] == 0, "Python and Rust agree (no mismatch)", after)
        check(
            after["overhead_samples"] > 0 and after["overhead_p99_ms"] is not None,
            "decision time is sampled",
            after,
        )
        print(
            f"    decision overhead p50 {after['overhead_p50_ms']} ms, p99 {after['overhead_p99_ms']} ms"
        )
        check(after["rust_served"] == 0, "nothing is served by Rust in shadow", after)

        print("\n→ rust: gateway-rs decides")
        blocks_before = (
            api.get(
                f"/guardrails/events?guardrail_name=fin-{suffix}&decision=block&limit=200",
                headers=session,
            )
            .json()
            .get("total", 0)
        )
        resp = api.put("/gateway/engine", headers=session, json={"engine": "rust"})
        check(
            resp.status_code == 200 and resp.json()["engine"] == "rust",
            "switched to rust with shadow evidence (no force)",
            resp.text[:200],
        )
        check(
            _wait(snapshot_engine, lambda v: v == "rust") == "rust",
            "the snapshot carries rust",
            snapshot_engine(),
        )
        time.sleep(1)  # gateway-rs re-reads the snapshot on the invalidation message
        before = stats()
        rust_calls = calls("rust")
        expected = before["rust_served"] + 1 + (1 if "ok" in rust_calls else 0)
        after = _wait(stats, lambda s: s["rust_served"] >= expected)
        check(
            after["rust_served"] >= expected,
            "requests are decided by gateway-rs",
            {"before": before, "after": after},
        )
        for name in ("block", "no_route"):
            check(
                rust_calls[name].json() == shadow_calls[name].json(),
                f"rust answers {name} exactly as Python did",
                (rust_calls[name].text[:120], shadow_calls[name].text[:120]),
            )
        blocks = _wait(
            lambda: (
                api.get(
                    f"/guardrails/events?guardrail_name=fin-{suffix}&decision=block&limit=200",
                    headers=session,
                )
                .json()
                .get("total", 0)
            ),
            lambda n: n > blocks_before,
        )
        check(
            blocks > blocks_before,
            "a Rust-decided block is recorded as a guardrail event",
            (blocks_before, blocks),
        )

        if cfg.mock_provider_url:
            print("\n→ exact cache served by gateway-rs (Wave 5.5)")
            profile = api.post(
                "/response-cache",
                headers=session,
                json={"name": f"e2e-cache-{suffix}", "is_enabled": True, "ttl_seconds": 300},
            )
            check(profile.status_code == 201, "cache profile created", profile.text[:200])
            time.sleep(1)  # the snapshot is republished and re-read

            def cached_chat() -> httpx.Response:
                return gateway.post(
                    "/gateway/chat/completions",
                    headers={"Authorization": f"Bearer {raw_key}"},
                    json={
                        "model": alias,
                        "messages": [{"role": "user", "content": f"cache me {suffix}"}],
                        "cache": True,
                    },
                )

            served_before = stats()["rust_served"]
            first = cached_chat()
            check(
                first.status_code == 200
                and "cache=miss" in first.headers.get("x-runledger-decision", ""),
                "the first call misses the cache",
                f"{first.status_code} {first.headers.get('x-runledger-decision')}",
            )
            # The finalize stores the answer in Postgres and its Redis mirror.
            hit = None
            for _ in range(20):
                time.sleep(0.5)
                hit = cached_chat()
                if hit.headers.get("x-runledger-cache") == "exact":
                    break
            check(
                hit is not None
                and hit.status_code == 200
                and hit.headers.get("x-runledger-cache") == "exact"
                and hit.json() == first.json(),
                "a repeat is answered from the exact cache, unchanged",
                (hit.status_code, dict(hit.headers)) if hit is not None else None,
            )
            after_hit = _wait(stats, lambda s: s["rust_served"] >= served_before + 2)
            check(
                after_hit["rust_served"] >= served_before + 2
                and after_hit.get("fallback_reasons", {}).get("exact_cache_lookup", 0) == 0,
                "gateway-rs decided the miss and the hit (no exact_cache_lookup fallback)",
                after_hit,
            )
            cache_stats = _wait(
                lambda: api.get("/response-cache/stats", headers=session).json(),
                lambda st: st.get("total_hits", 0) >= 1,
            )
            check(
                cache_stats.get("total_hits", 0) >= 1 and cache_stats.get("total_misses", 0) >= 1,
                "the writer counts the Rust-served hit and miss",
                cache_stats,
            )
            hits = _wait(
                lambda: api.get(
                    "/gateway/requests?status=cache_hit&limit=50", headers=session
                ).json(),
                lambda body: bool(body.get("items") if isinstance(body, dict) else body),
            )
            check(
                bool(hits.get("items") if isinstance(hits, dict) else hits),
                "the hit is recorded as a cache_hit request",
                str(hits)[:200],
            )
            api.delete(f"/response-cache/{profile.json()['id']}", headers=session)

        print("\n→ rollback")
        resp = api.put("/gateway/engine", headers=session, json={"engine": "python"})
        check(
            resp.status_code == 200 and resp.json()["engine"] == "python",
            "rolled back to python",
            resp.text[:200],
        )
        check(
            _wait(snapshot_engine, lambda v: v == "python") == "python",
            "the snapshot carries python",
            snapshot_engine(),
        )
        time.sleep(1)
        served = stats()["rust_served"]
        check(chat(f"{alias}-none").status_code == 502, "python still answers", "")
        time.sleep(1)
        check(stats()["rust_served"] == served, "nothing more is served by Rust", served)

        print("\n→ System Status")
        status = api.get("/system/status", headers={"Authorization": f"Bearer {platform_token}"})
        engine = status.json().get("gateway_engine") if status.status_code == 200 else None
        check(
            engine is not None
            and engine["status"] in ("ok", "idle", "degraded")
            and set(engine["workspaces_by_engine"]) == {"python", "shadow", "rust"}
            and "fallback_reasons" in engine["window"],
            "System Status shows the decision engine rollout",
            status.text[:300],
        )
        return check
    finally:
        if tenant_id and not cfg.keep:
            api.delete(f"/admin/tenants/{tenant_id}", headers=admin)


@pytest.mark.live
def test_gateway_engine(e2e: E2EConfig, admin_token: str) -> None:
    check = run(e2e, admin_token)
    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    assert not check.failures, f"failed: {check.failures}"
