"""
21 · Gateway policies: change routes safely, fail over, and put a tier on an API key.

  1. Ask the role matrix what this user may change (GET /gateway/role-matrix).
  2. Test request: dry-run an alias through route selection — chosen route, estimated
     cost, recent latency — without calling a provider (POST /gateway/routes/preview).
  3. Fallback: give a primary route a second alias to fall back to. Preview the change
     first (POST /gateway/routes/{id}/preview-change: the field diff a save would apply),
     then save it in merge mode so config keys you didn't send are kept.
  4. Budget tier on an API key: allowed models plus requests and tokens per minute,
     enforced by the gateway preflight for every request made with that key. A model
     outside the list is refused with 403.
  5. The audit trail those changes left.

Docs: docs/gateway/administration.mdx, docs/gateway/runtime-controls.mdx,
      docs/governance/audit-log.mdx · Dashboard: /gateway (Routes, Advanced), Audit Log (/audit)
"""

from __future__ import annotations

import json

import httpx
from _common import (
    GATEWAY_URL,
    chat,
    check,
    ensure_chat_route,
    expect,
    gateway,
    management,
    on_exit,
    run,
    step,
    suffix,
)


def main() -> None:
    s = management()

    step("1. What may I change?")
    matrix = expect(s.get("/gateway/role-matrix"))
    print(f"  caller level: {matrix['caller_level']}; routes writable: {matrix['capabilities']['routes']['write']}")
    check(matrix["capabilities"]["routes"]["write"], "this user can't change routes (an org admin is needed)")

    step("2. Test request (dry run, no provider call)")
    backup = ensure_chat_route()
    primary = ensure_chat_route()
    preview = expect(
        s.post(
            "/gateway/routes/preview",
            json={"model": primary["alias"], "prompt": "Summarise this ticket in two sentences.", "expected_output_tokens": 200},
        )
    )
    print(
        f"  '{primary['alias']}' -> route {preview['selected_route_id']} ({preview['decision_reason']}), "
        f"est. ${preview['est_cost_usd']}, p50 {preview['p50_latency_ms']} ms"
    )

    step("3. Preview and save a fallback")
    change = {"merge_configs": True, "fallback_config": {"fallbacks": [{"alias": backup["alias"]}]}}
    diff = expect(s.post(f"/gateway/routes/{primary['id']}/preview-change", json=change))
    for c in diff["changes"]:
        print(f"  {c['field']}: {json.dumps(c['before'])} -> {json.dumps(c['after'])}")
    for w in diff["warnings"]:
        print(f"  ! {w}")
    expect(s.put(f"/gateway/routes/{primary['id']}", json=change))
    saved = expect(s.get(f"/gateway/routes/{primary['id']}"))
    check(saved["fallback_config"]["fallbacks"][0]["alias"] == backup["alias"], "fallback not saved")
    # Fallbacks fire on timeouts, 5xx and rate limits; add "on": ["context_window"] (or
    # "content_policy", "timeout") to fall back only for that cause.
    resp = chat(gateway(), primary["alias"], "Is my order shipped?", cache=False)
    expect(resp, 200)
    print(f"  live request: {resp.headers.get('x-runledger-decision')}")

    step("4. A budget tier on a dedicated API key")
    tier = expect(
        s.post(
            "/budget-tiers",
            json={"name": f"example-{suffix()}", "rpm_limit": 60, "tpm_limit": 50_000, "allowed_models": [backup["alias"]]},
        )
    )
    on_exit("delete tier", lambda: s.delete(f"/budget-tiers/{tier['id']}"))
    key = expect(s.post("/settings/api-keys", json={"name": f"tiered-{suffix()}", "scopes": ["gateway"]}))
    on_exit("revoke tiered key", lambda: s.delete(f"/settings/api-keys/{key['id']}"))
    expect(s.put(f"/budget-tiers/assign/{key['id']}", params={"tier_id": tier["id"]}))
    print(f"  tier {tier['name']}: 60 req/min, 50k tokens/min, models {tier['allowed_models']} -> key {key['key_prefix']}…")
    with httpx.Client(base_url=GATEWAY_URL, headers={"Authorization": f"Bearer {key['key']}"}, timeout=60) as tiered:
        allowed = chat(tiered, backup["alias"], "hello", cache=False)
        refused = chat(tiered, primary["alias"], "hello", cache=False)
    print(f"  allowed model -> {allowed.status_code}; model outside the tier -> {refused.status_code}")
    check(allowed.status_code == 200 and refused.status_code == 403, "the tier should allow only its models")

    step("5. Audit trail")
    for action in ("gateway_route.updated", "budget_tier.created"):
        events = expect(s.get("/audit/events", params={"action": action, "limit": 1}))["items"]
        if events:
            print(f"  {events[0]['action']} by {events[0]['actor_label']} at {events[0]['created_at']}")


if __name__ == "__main__":
    run(main)
