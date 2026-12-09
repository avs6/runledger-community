"""End-to-end verification of gateway administration against a running API (stream W1-C).

Replays what a gateway admin does and asserts every step:

  1. Signs in and mints a throwaway workload API key.
  2. Role matrix: the session sees its capabilities; the workload key reads but can't change.
  3. Routes: creates a routing group and a route in it for a unique alias, then asserts
     - renaming the grouped route's alias is refused (400) and renaming the group is refused (409);
     - a merge-mode edit of fallback_config keeps the keys it didn't send;
     - preview-change returns the diff without saving;
     - the test-request dry run selects the route and reports cost and latency fields;
     - Headroom (Wave 4): a merge edit stores context_compiler_config.headroom and keeps the
       other compiler keys; the dry run with include_headroom returns the decision's headroom
       object (skipped/disabled for the saved, off config; a valid status for an unsaved
       override); the request log accepts the Headroom filter and sort, rejects bad values.
  4. Flywheel: "headroom" is an action-space dimension (saved and read back), an unknown
     action is refused (422), and the settings are restored.
  5. Policies: a policy naming a route of another alias is refused (422); an unknown
     policy_type on update is refused (422). Analyze: the policy's traffic analysis and the
     alias's pending Flywheel recommendations both load.
  5. Budget tiers: creates a tier with allowed_models and rpm_limit, assigns it to the key,
     clears rpm_limit with null, then deletes it and asserts it is inactive and not default.
     Optional (RUNLEDGER_E2E_GATEWAY_URL): a request for a model outside allowed_models gets 403.
  6. Pricing sync: dry run returns the catalog summary (platform admins; skipped otherwise).
  7. Audit: the route, policy-free and tier changes above appear in /audit/events.
  8. Optional (RUNLEDGER_E2E_GATEWAY_URL + RUNLEDGER_E2E_MOCK_PROVIDER_PORT, needs an ``ollama`` provider that answers,
     e.g. tests/e2e/helpers/mock_openai_provider.py behind OLLAMA_BASE_URL): real calls through
     gateway-rs show that
     - the tier's tokens-per-minute limit counts the provider's real tokens after each call
       (two 700-token reservations fit a 1000 TPM tier because each call used ~10 tokens),
       and still refuses a request whose reservation would overflow it (429 tier_tpm);
     - a route's daily cost cap is enforced from its Redis counters once spend reaches it
       (429, X-Cost-Cap-Reason: daily_limit_exceeded);
     - streamed calls (W5-0): the stream ends right after its last event (no Nagle stall at the
       end, gateway-rs serves with TCP_NODELAY), each stream is recorded once with its real
       tokens (its runtime event, sent in the background, still lands before its finalize),
       and the route stays healthy after the background route-health reports;
     - a round-robin group serves each of its three routes once per turn, in priority
       order, and repeats (Wave 5.5 #14).

Everything created is deleted at the end (set RUNLEDGER_E2E_KEEP=1 to inspect it in the UI).

Usage:
    pytest tests/e2e/test_gateway_admin.py   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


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


class Api:
    def __init__(self, base_url: str) -> None:
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=30)

    def call(
        self, method: str, path: str, key: str | None = None, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.http.request(method, path, headers=headers, json=body)


def _live_round_robin(
    api: Api,
    check: Check,
    args: argparse.Namespace,
    session: str,
    suffix: str,
    created: dict[str, list[str]],
) -> None:
    """A round-robin group rotates through its routes in a fixed order (Wave 5.5 #14;
    it used to pick at random). Rust hands these groups to the Python preflight, which
    keeps the rotation counter in Redis."""
    print("\n→ live round-robin group")
    rr_alias = f"verify-rr-{suffix}"
    key_resp = api.call("POST", "/settings/api-keys", session, {"name": f"verify-rr-{suffix}"})
    check(key_resp.status_code in (200, 201), "round-robin key created", key_resp.text[:200])
    if key_resp.status_code not in (200, 201):
        return
    created["keys"].append(key_resp.json()["id"])
    rr_key = key_resp.json()["key"]
    group = api.call(
        "POST",
        "/gateway/routing-groups",
        session,
        {"alias": rr_alias, "name": f"verify rr {suffix}", "strategy_type": "round_robin"},
    )
    check(group.status_code == 201, "round-robin group created", group.text[:200])
    if group.status_code != 201:
        return
    created["groups"].append(group.json()["id"])
    models = [f"verify-rr-{suffix}-{n}" for n in ("a", "b", "c")]
    for priority, model in enumerate(models):
        r = api.call(
            "POST",
            "/gateway/routes",
            session,
            {
                "alias": rr_alias,
                "provider": "ollama",
                "target_model": model,
                "routing_group_id": group.json()["id"],
                "priority": priority + 1,
            },
        )
        check(r.status_code == 201, f"route {model} in the group", r.text[:200])
        if r.status_code != 201:
            return
        created["routes"].append(r.json()["id"])
    served = []
    for _ in range(6):
        r = httpx.post(
            f"{args.gateway_url.rstrip('/')}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {rr_key}"},
            json={
                "model": rr_alias,
                "messages": [{"role": "user", "content": "hi"}],
                "cache": False,
            },
            timeout=30,
        )
        served.append(r.json().get("model") if r.status_code == 200 else r.status_code)
    check(
        len(set(served[:3])) == 3 and served[3:] == served[:3],
        "the group serves each route once per turn, in the same order",
        served,
    )
    check(
        served[:3] == models,
        "a new group's first turn follows route priority",
        served,
    )


def _live_calls(
    api: Api,
    check: Check,
    args: argparse.Namespace,
    session: str,
    suffix: str,
    created: dict[str, list[str]],
) -> None:
    """Real calls through gateway-rs: tier TPM on real tokens (G-02), Redis-backed
    route cost caps (cd:gw-perf). A unique model name keeps the test price off real
    traffic."""
    print("\n→ live gateway calls (tier TPM on real tokens, route cost cap)")
    model = f"verify-model-{suffix}"
    live_alias = f"verify-live-{suffix}"
    key_resp = api.call("POST", "/settings/api-keys", session, {"name": f"verify-live-{suffix}"})
    check(key_resp.status_code in (200, 201), "live-call key created", key_resp.text[:200])
    if key_resp.status_code not in (200, 201):
        return
    live_key_id, live_key = key_resp.json()["id"], key_resp.json()["key"]
    created["keys"].append(live_key_id)
    tier = api.call(
        "POST", "/budget-tiers", session, {"name": f"verify-tpm-{suffix}", "tpm_limit": 1000}
    )
    check(tier.status_code == 201, "1000 TPM tier created", tier.text[:200])
    if tier.status_code != 201:
        return
    created["tiers"].append(tier.json()["id"])
    api.call("PUT", f"/budget-tiers/assign/{live_key_id}?tier_id={tier.json()['id']}", session)
    # $1000 per 1M tokens in and out: each mock call (7 + 3 tokens) costs $0.01.
    price = api.call(
        "POST",
        "/providers/pricing",
        session,
        {
            "provider": "ollama",
            "model": model,
            "input_cost_per_1m": 1000,
            "output_cost_per_1m": 1000,
        },
    )
    check(price.status_code == 201, "test price created", price.text[:200])
    if price.status_code == 201:
        created["pricing"].append(price.json()["id"])
    route = api.call(
        "POST",
        "/gateway/routes",
        session,
        {
            "alias": live_alias,
            "provider": "ollama",
            "target_model": model,
            "daily_cost_limit_usd": "0.015",
        },
    )
    check(route.status_code == 201, "route with a $0.015 daily cap created", route.text[:200])
    if route.status_code != 201:
        return
    created["routes"].append(route.json()["id"])

    def chat(max_tokens: int) -> httpx.Response:
        return httpx.post(
            f"{args.gateway_url.rstrip('/')}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {live_key}"},
            json={
                "model": live_alias,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": max_tokens,
                "cache": False,
            },
            timeout=60,
        )

    first = chat(700)
    check(first.status_code == 200, "first call (700-token reservation) succeeds", first.text[:200])
    usage = (first.json().get("usage") or {}) if first.status_code == 200 else {}
    real = int(usage.get("total_tokens") or 0)
    check(0 < real < 100, "the provider reported real usage", usage)
    time.sleep(1)
    second = chat(700)
    check(
        second.status_code == 200,
        "TPM counts real tokens: a second 700-token reservation fits a 1000 TPM tier",
        f"{second.status_code} {second.text[:200]}",
    )
    time.sleep(1)
    over = chat(990)
    check(
        over.status_code == 429 and over.headers.get("x-runledger-limit-reason") == "tier_tpm",
        "a reservation that would overflow the tier is refused (429 tier_tpm)",
        f"{over.status_code} {dict(over.headers).get('x-runledger-limit-reason')} {over.text[:120]}",
    )
    # Two calls spent $0.02 >= $0.015. Decisions are reused for up to 5 s, so wait that out.
    time.sleep(6)
    capped = chat(10)
    check(
        capped.status_code == 429
        and capped.headers.get("x-cost-cap-reason") == "daily_limit_exceeded"
        and capped.headers.get("x-runledger-spend-control") == "route_cap",
        "the route's daily cost cap refuses the next call (429 daily_limit_exceeded)",
        f"{capped.status_code} {dict(capped.headers).get('x-cost-cap-reason')} {capped.text[:120]}",
    )


def _live_streams(
    api: Api,
    check: Check,
    args: argparse.Namespace,
    session: str,
    suffix: str,
    created: dict[str, list[str]],
) -> None:
    """Streamed calls through gateway-rs (W5-0): end-of-stream stall, one recorded row per
    stream with real tokens, route health after background route-result reports."""
    print("\n→ live streamed calls (end-of-stream stall, recording, route health)")
    alias = f"verify-stream-{suffix}"
    key_resp = api.call("POST", "/settings/api-keys", session, {"name": f"verify-stream-{suffix}"})
    check(key_resp.status_code in (200, 201), "stream key created", key_resp.text[:200])
    if key_resp.status_code not in (200, 201):
        return
    created["keys"].append(key_resp.json()["id"])
    stream_key = key_resp.json()["key"]
    route = api.call(
        "POST",
        "/gateway/routes",
        session,
        {"alias": alias, "provider": "ollama", "target_model": f"verify-stream-model-{suffix}"},
    )
    check(route.status_code == 201, "stream route created", route.text[:200])
    if route.status_code != 201:
        return
    route_id = route.json()["id"]
    created["routes"].append(route_id)

    calls = 5
    stalls: list[float] = []
    complete = 0
    for _ in range(calls):
        with httpx.stream(
            "POST",
            f"{args.gateway_url.rstrip('/')}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {stream_key}"},
            json={
                "model": alias,
                "messages": [{"role": "user", "content": "ping"}],
                "stream": True,
                "cache": False,
            },
            timeout=60,
        ) as resp:
            if resp.status_code != 200:
                check(False, "streamed call 200", f"{resp.status_code} {resp.read()[:200]!r}")
                return
            done_at = None
            for line in resp.iter_lines():
                if line.strip() == "data: [DONE]":
                    done_at = time.perf_counter()
            ended_at = time.perf_counter()
        if done_at is not None:
            complete += 1
            stalls.append((ended_at - done_at) * 1000)
    check(complete == calls, f"{calls} streams arrive whole, ending in [DONE]", complete)
    stalls.sort()
    median = stalls[len(stalls) // 2] if stalls else None
    # Nagle held the 5-byte end-of-stream chunk for the client's delayed ACK: ~40 ms or more.
    # Docker Desktop's port proxy (a Windows or macOS host) acknowledges at once and hides it;
    # a Linux host, or docs/review/rust-hot-path-spike/stream_end_probe.py in the compose
    # network, sees it.
    check(
        median is not None and median < 20,
        "the stream ends right after [DONE] (no end-of-stream stall)",
        f"median {median} ms, all {[round(x, 1) for x in stalls]}",
    )

    rows: list[dict[str, Any]] = []
    for _ in range(20):  # finalize runs after each stream ends
        time.sleep(0.5)
        listed = api.call("GET", f"/gateway/requests?alias={alias}&limit=50", session)
        rows = listed.json().get("items", []) if listed.status_code == 200 else []
        if len(rows) >= calls and all(r.get("input_tokens") for r in rows):
            break
    check(
        len(rows) == calls,
        "each stream is recorded once (event row completed in place by finalize)",
        len(rows),
    )
    check(
        bool(rows)
        and all(r.get("status") == "success" and (r.get("input_tokens") or 0) > 0 for r in rows),
        "every streamed row has its real tokens and success status",
        [(r.get("status"), r.get("input_tokens")) for r in rows],
    )
    health = api.call("GET", f"/gateway/routes/{route_id}", session)
    body = health.json() if health.status_code == 200 else {}
    check(
        health.status_code == 200
        and not body.get("consecutive_health_failures")
        and body.get("disabled_reason") is None
        and body.get("cooldown_until") is None,
        "route stays healthy after background route-health reports",
        {k: body.get(k) for k in ("consecutive_health_failures", "disabled_reason")},
    )


def run(args: argparse.Namespace) -> int:
    api = Api(args.base_url)
    check = Check()
    suffix = uuid.uuid4().hex[:8]
    alias = f"verify-gw-{suffix}"
    other_alias = f"verify-gw-other-{suffix}"

    login = api.call("POST", "/auth/login", body={"email": args.email, "password": args.password})
    if login.status_code != 200:
        print(f"Sign-in failed ({login.status_code}): {login.text}")
        return 2
    session = login.json()["api_key"]
    key_resp = api.call("POST", "/settings/api-keys", session, {"name": f"verify-gw-{suffix}"})
    if key_resp.status_code not in (200, 201):
        print(f"API key creation failed ({key_resp.status_code}): {key_resp.text}")
        return 2
    key_id, raw_key = key_resp.json()["id"], key_resp.json()["key"]

    created: dict[str, list[str]] = {
        "routes": [],
        "groups": [],
        "policies": [],
        "tiers": [],
        "pricing": [],
        "keys": [],
    }
    try:
        print("\n→ role matrix")
        rm = api.call("GET", "/gateway/role-matrix", session)
        check(rm.status_code == 200, "session reads the role matrix", rm.text)
        body = rm.json() if rm.status_code == 200 else {}
        check(
            body.get("matrix", {}).get("flywheel", {}).get("apply") == "org_admin",
            "flywheel apply needs an org admin",
        )
        wl = api.call("GET", "/gateway/role-matrix", raw_key).json()
        check(wl.get("caller_level") == "workload", "workload key is reported as workload", wl)
        check(
            wl.get("capabilities", {}).get("routes", {}).get("write") is False,
            "workload key can't change routes",
        )
        denied = api.call(
            "POST",
            "/gateway/routes",
            raw_key,
            {"alias": alias, "provider": "ollama", "target_model": "llama3"},
        )
        check(
            denied.status_code in (401, 403),
            "workload key is refused on route create",
            denied.status_code,
        )

        print("\n→ routes, groups and invariants")
        group = api.call(
            "POST",
            "/gateway/routing-groups",
            session,
            {"alias": alias, "name": f"verify group {suffix}"},
        )
        check(group.status_code == 201, "routing group created", group.text)
        group_id = group.json()["id"]
        created["groups"].append(group_id)
        route = api.call(
            "POST",
            "/gateway/routes",
            session,
            {
                "alias": alias,
                "provider": "ollama",
                "target_model": "llama3.1:8b",
                "routing_group_id": group_id,
                "fallback_config": {
                    "aliases": ["a"],
                    "fallbacks": [{"alias": "big", "on": ["context_window"]}],
                },
            },
        )
        check(route.status_code == 201, "route created in the group", route.text)
        route_id = route.json()["id"]
        created["routes"].append(route_id)
        other = api.call(
            "POST",
            "/gateway/routes",
            session,
            {"alias": other_alias, "provider": "ollama", "target_model": "llama3.1:8b"},
        )
        check(other.status_code == 201, "second route for another alias", other.text)
        other_id = other.json()["id"]
        created["routes"].append(other_id)

        r = api.call("PUT", f"/gateway/routes/{route_id}", session, {"alias": f"{alias}-x"})
        check(
            r.status_code == 400, "renaming a grouped route's alias is refused (400)", r.status_code
        )
        r = api.call("PUT", f"/gateway/routing-groups/{group_id}", session, {"alias": f"{alias}-x"})
        check(r.status_code == 409, "renaming a group with routes is refused (409)", r.status_code)

        r = api.call(
            "PUT",
            f"/gateway/routes/{route_id}",
            session,
            {"merge_configs": True, "fallback_config": {"aliases": ["b"]}},
        )
        cfg = r.json().get("fallback_config") or {} if r.status_code == 200 else {}
        check(
            r.status_code == 200 and cfg.get("aliases") == ["b"],
            "merge edit replaced aliases",
            r.text,
        )
        check(
            cfg.get("fallbacks") == [{"alias": "big", "on": ["context_window"]}],
            "merge edit kept the fallback rules it didn't send",
            cfg,
        )

        pv = api.call(
            "POST",
            f"/gateway/routes/{route_id}/preview-change",
            session,
            {"target_model": "llama3.2:3b", "is_active": False},
        )
        fields = (
            {c["field"] for c in pv.json().get("changes", [])} if pv.status_code == 200 else set()
        )
        check(fields == {"target_model", "is_active"}, "preview-change lists the diff", pv.text)
        check(
            bool(pv.json().get("warnings")) if pv.status_code == 200 else False,
            "preview-change warns that the route stops serving",
        )
        still = api.call("GET", f"/gateway/routes/{route_id}", session).json()
        check(
            still.get("target_model") == "llama3.1:8b" and still.get("is_active") is True,
            "preview-change saved nothing",
        )

        test = api.call(
            "POST", "/gateway/routes/preview", session, {"model": alias, "prompt": "hi"}
        )
        tb = test.json() if test.status_code == 200 else {}
        check(
            test.status_code == 200 and tb.get("selected_route_id") == route_id,
            "test request selects the route",
            test.text,
        )
        check(
            "est_cost_usd" in tb and "p50_latency_ms" in tb, "test request reports cost and latency"
        )

        print("\n→ Headroom on the route (Wave 4)")
        r = api.call(
            "PUT",
            f"/gateway/routes/{route_id}",
            session,
            {"merge_configs": True, "context_compiler_config": {"token_threshold": 0}},
        )
        check(r.status_code == 200, "compiler config set", r.text)
        hr_cfg = {
            "enabled": False,
            "mode": "cache",
            "kompress": True,
            "compressors": None,
            "protect_recent_turns": 2,
            "min_tokens": 500,
            "lossless_only": False,
            "verbosity_steering": False,
        }
        r = api.call(
            "PUT",
            f"/gateway/routes/{route_id}",
            session,
            {"merge_configs": True, "context_compiler_config": {"headroom": hr_cfg}},
        )
        ccc = (r.json().get("context_compiler_config") or {}) if r.status_code == 200 else {}
        check(
            r.status_code == 200 and (ccc.get("headroom") or {}).get("mode") == "cache",
            "merge edit stores the Headroom config",
            r.text[:300],
        )
        check(ccc.get("token_threshold") == 0, "merge edit kept the other compiler keys", ccc)
        check(
            (ccc.get("headroom") or {}).get("verbosity_steering") is False,
            "verbosity steering stays off unless the route opts in",
            ccc,
        )
        hp = api.call(
            "POST",
            "/gateway/routes/preview",
            session,
            {"model": alias, "prompt": "x " * 2000, "include_headroom": True},
        )
        hpb = (hp.json().get("headroom") or {}) if hp.status_code == 200 else {}
        check(
            hp.status_code == 200
            and hpb.get("status") == "skipped"
            and hpb.get("reason") == "disabled",
            "preview of the saved (off) config reports headroom skipped: disabled",
            hp.text[:300],
        )
        hp = api.call(
            "POST",
            "/gateway/routes/preview",
            session,
            {
                "model": alias,
                "prompt": "x " * 2000,
                "include_headroom": True,
                "headroom": {**hr_cfg, "enabled": True, "mode": "token"},
            },
        )
        hpb = (hp.json().get("headroom") or {}) if hp.status_code == 200 else {}
        check(
            hp.status_code == 200
            and hpb.get("status") in ("applied", "skipped", "failed_open")
            and {"mode", "tokens_saved", "cost_saved_usd", "reason"} <= set(hpb)
            and (hpb.get("config") or {}).get("mode") == "token",
            "preview of an unsaved override returns the decision's headroom object",
            hp.text[:300],
        )
        plain = api.call("POST", "/gateway/routes/preview", session, {"model": alias}).json()
        check(plain.get("headroom") is None, "the plain test request leaves Headroom out", plain)
        log = api.call(
            "GET",
            "/gateway/requests?headroom_status=applied&sort=-headroom_tokens_saved&limit=5",
            session,
        )
        check(log.status_code == 200, "request log filters and sorts by Headroom", log.text[:200])
        check(
            all(i.get("headroom_status") == "applied" for i in log.json().get("items", []))
            if log.status_code == 200
            else False,
            "headroom_status=applied returns only applied requests",
        )
        bad = api.call("GET", "/gateway/requests?headroom_status=maybe", session)
        check(bad.status_code == 422, "request log: unknown headroom_status is a 422")

        print("\n→ Flywheel: Headroom action dimension")
        fw_before = api.call("GET", "/gateway/flywheel/settings", session)
        check(fw_before.status_code == 200, "flywheel settings load", fw_before.text[:200])
        keep_actions = (
            fw_before.json().get("action_space") if fw_before.status_code == 200 else None
        )
        try:
            r = api.call(
                "PUT",
                "/gateway/flywheel/settings",
                session,
                {"action_space": ["model", "stages", "headroom"]},
            )
            check(
                r.status_code == 200 and "headroom" in r.json().get("action_space", []),
                "headroom is a Flywheel action dimension",
                r.text[:200],
            )
            r = api.call(
                "PUT", "/gateway/flywheel/settings", session, {"action_space": ["teleport"]}
            )
            check(r.status_code == 422, "unknown Flywheel action is refused (422)", r.status_code)
        finally:
            if keep_actions is not None:
                api.call(
                    "PUT", "/gateway/flywheel/settings", session, {"action_space": keep_actions}
                )

        print("\n→ routing policies")
        r = api.call(
            "POST",
            "/gateway/policies",
            session,
            {"alias": alias, "policy_type": "weighted", "config": {"weights": {other_id: 1}}},
        )
        check(
            r.status_code == 422,
            "policy naming another alias's route is refused (422)",
            r.status_code,
        )
        pol = api.call(
            "POST",
            "/gateway/policies",
            session,
            {"alias": alias, "policy_type": "weighted", "config": {"weights": {route_id: 1}}},
        )
        check(pol.status_code == 201, "policy with its own route is accepted", pol.text)
        if pol.status_code == 201:
            created["policies"].append(pol.json()["id"])
            r = api.call(
                "PUT",
                f"/gateway/policies/{pol.json()['id']}",
                session,
                {"policy_type": "random_pick"},
            )
            check(
                r.status_code == 422,
                "unknown policy_type on update is refused (422)",
                r.status_code,
            )
            r = api.call("GET", f"/gateway/policies/{pol.json()['id']}/analysis", session)
            check(r.status_code == 200, "policy traffic analysis loads", r.text)
            r = api.call(
                "GET", f"/gateway/flywheel/recommendations?status=pending&alias={alias}", session
            )
            check(
                r.status_code == 200 and r.json() == {"items": [], "total": 0},
                "a new alias has no Flywheel recommendations (other segments are left out)",
                r.text,
            )

        print("\n→ budget tiers")
        tier = api.call(
            "POST",
            "/budget-tiers",
            session,
            {
                "name": f"verify-tier-{suffix}",
                "rpm_limit": 1000,
                "allowed_models": [alias],
            },
        )
        check(tier.status_code == 201, "tier created", tier.text)
        tier_id = tier.json()["id"]
        created["tiers"].append(tier_id)
        r = api.call("PUT", f"/budget-tiers/assign/{key_id}?tier_id={tier_id}", session)
        check(r.status_code == 200, "tier assigned to the key", r.text)
        r = api.call("PUT", f"/budget-tiers/{tier_id}", session, {"rpm_limit": None})
        check(
            r.status_code == 200 and r.json().get("rpm_limit") is None,
            "null clears rpm_limit",
            r.text,
        )
        if args.gateway_url:
            gw = httpx.post(
                f"{args.gateway_url.rstrip('/')}/gateway/chat/completions",
                headers={"Authorization": f"Bearer {raw_key}"},
                json={"model": other_alias, "messages": [{"role": "user", "content": "hi"}]},
                timeout=30,
            )
            check(
                gw.status_code == 403,
                "gateway refuses a model outside allowed_models (403)",
                f"{gw.status_code} {gw.text[:200]}",
            )
        r = api.call("DELETE", f"/budget-tiers/{tier_id}", session)
        check(r.status_code == 204, "tier deleted", r.status_code)
        gone = api.call("GET", f"/budget-tiers/{tier_id}", session).json()
        check(
            gone.get("is_active") is False and gone.get("is_default") is False,
            "deleted tier is inactive and not default",
            gone,
        )

        print("\n→ pricing sync")
        sync = api.call("POST", "/providers/pricing/sync", session, {"dry_run": True})
        if sync.status_code == 403:
            print("  · skipped (needs a platform admin)")
        else:
            check(
                sync.status_code == 200 and sync.json().get("total", 0) > 0,
                "dry-run sync parses the deployment catalog",
                sync.text[:200],
            )

        if args.gateway_url and args.live_calls:
            _live_calls(api, check, args, session, suffix, created)
            _live_streams(api, check, args, session, suffix, created)
            _live_round_robin(api, check, args, session, suffix, created)
        else:
            print(
                "\n→ live gateway calls skipped (set RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT)"
            )

        print("\n→ audit trail")
        for action in (
            "gateway_route.updated",
            "gateway_routing_group.created",
            "budget_tier.deleted",
            "budget_tier.assigned",
            "gateway_policy.created",
        ):
            ev = api.call("GET", f"/audit/events?action={action}&limit=50", session)
            items = ev.json().get("items", []) if ev.status_code == 200 else []
            check(
                any(i.get("action") == action for i in items), f"audit has {action}", ev.status_code
            )
    finally:
        if not args.keep:
            for pid in created["policies"]:
                api.call("DELETE", f"/gateway/policies/{pid}", session)
            for rid in created["routes"]:
                api.call("DELETE", f"/gateway/routes/{rid}", session)
            for gid in created["groups"]:
                api.call("DELETE", f"/gateway/routing-groups/{gid}", session)
            for tid in created["tiers"]:
                api.call("DELETE", f"/budget-tiers/{tid}", session)
            for pid in created["pricing"]:
                api.call("DELETE", f"/providers/pricing/{pid}", session)
            for kid in created["keys"]:
                api.call("DELETE", f"/settings/api-keys/{kid}", session)
            api.call("DELETE", f"/settings/api-keys/{key_id}", session)

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8201")
    parser.add_argument("--gateway-url", default=None)
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    parser.add_argument("--keep", action="store_true", help="Keep what was created")
    parser.add_argument(
        "--live-calls",
        action="store_true",
        help="Make real gateway calls (needs an ollama provider that answers, e.g. the mock)",
    )
    return parser


@pytest.mark.live
def test_gateway_admin(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"
