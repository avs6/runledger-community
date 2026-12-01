"""
40 · Budgets: simulate, enforce at the gateway, watch the burn-down, hold a runaway.

  1. Price the example model so its calls cost something (a workspace price).
  2. Simulate a budget against the last 30 days before creating it: how often it would
     have tripped, and how many calls it would have affected.
  3. A tiny monthly block budget on a workflow (scope_type feature_tag). Gateway calls
     for that workflow go through until the spend reaches the limit, then get 429.
     Other actions: notify, downgrade (downgrade_to_model), throttle, fallback.
  4. Edit the budget; read spend, burn-down (run rate, forecast breach date) and the
     recorded breaches.
  5. Budgets on other scopes: one API key (scope_type api_key), an access group, a model
     pattern (gpt-4* for one key). Listing filters by scope.
  6. Runaway hold: stop one session immediately, whatever its budgets say, then release
     it. GET /budgets/check is the pre-call check agents and the SDK use.
  7. Tags: a cost-center tag and an auto-tagging rule that labels every support-*
     workflow, so spend can be attributed (and charged back) by team.

Docs: docs/finops/budgets.mdx, docs/gateway/runtime-controls.mdx · Dashboard: FinOps › Budgets, Governance › Tags
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from _common import (
    EXAMPLE_MODEL,
    EXAMPLE_PROVIDER,
    chat,
    check,
    data_plane,
    ensure_chat_route,
    expect,
    gateway,
    management,
    on_exit,
    run,
    step,
    suffix,
)


def budget(s, **body) -> dict:
    created = expect(s.post("/budgets", json={"period_type": "monthly", "action": "notify", **body}))
    on_exit(f"delete budget {created['id'][:8]}", lambda: s.delete(f"/budgets/{created['id']}"))
    return created


def main() -> None:
    s = management()
    workflow = f"support-triage-{suffix()}"

    step("1. Price the example model")
    price = expect(
        s.post(
            "/providers/pricing",
            json={
                "provider": EXAMPLE_PROVIDER,
                "model": EXAMPLE_MODEL,
                "input_cost_per_1m": "100",
                "output_cost_per_1m": "100",
                "effective_from": datetime.now(UTC).isoformat(),
            },
        )
    )
    on_exit("delete price", lambda: s.delete(f"/providers/pricing/{price['id']}"))

    step("2. Simulate before you create")
    sim = expect(
        s.post(
            "/budgets/simulate",
            json={"scope_type": "workspace", "period_type": "daily", "limit_usd": "1", "action": "block", "days": 30},
        )
    )
    print(f"  {sim['summary']}")

    step("3. A block budget on a workflow, enforced at the gateway")
    b = budget(s, scope_type="feature_tag", scope_id=workflow, limit_usd="0.001", action="block")
    print(f"  block at ${b['limit_usd']}/month on workflow {workflow}")
    route = ensure_chat_route()
    gw = gateway()
    codes = []
    for attempt in range(1, 6):
        r = chat(gw, route["alias"], f"Summarise ticket #{attempt}", cache=False, metadata={"feature_tag": workflow})
        codes.append(r.status_code)
        if r.status_code == 429:
            print(f"  call {attempt}: 429 {r.json().get('detail')} (budget {r.headers.get('x-budget-id', '')[:8]})")
            break
        print(f"  call {attempt}: {r.status_code}")
    check(codes[0] == 200 and codes[-1] == 429, f"expected calls to pass and then be blocked, got {codes}")

    step("4. Edit, spend, burn-down, breaches")
    expect(s.put(f"/budgets/{b['id']}", json={"limit_usd": "0.002"}))
    got = expect(s.get(f"/budgets/{b['id']}"))
    print(f"  spend ${got['current_spend_usd']} of ${got['limit_usd']} ({got['pct_used']}%)")
    burn = expect(s.get(f"/budgets/{b['id']}/burndown"))
    print(f"  run rate ${float(burn['daily_run_rate_usd']):.4f}/day; forecast breach: {burn['forecast_breach_date'] or 'not this period'}")
    breaches = expect(s.get(f"/budgets/{b['id']}/breaches"))["items"]
    print(f"  {len(breaches)} breach(es) recorded")

    step("5. Budgets on other scopes")
    key = expect(s.post("/settings/api-keys", json={"name": f"batch-job-{suffix()}"}))
    on_exit("revoke key", lambda: s.delete(f"/settings/api-keys/{key['id']}"))
    group = expect(s.post("/access-groups", json={"name": f"analysts-{suffix()}"}))
    on_exit("delete group", lambda: s.delete(f"/access-groups/{group['id']}"))
    for body in (
        {"scope_type": "api_key", "scope_id": key["id"], "limit_usd": "20", "action": "block"},
        {"scope_type": "access_group", "scope_id": group["id"], "limit_usd": "100", "action": "notify"},
        {"scope_type": "model", "scope_id": "gpt-4*", "api_key_id": key["id"], "period_type": "daily", "limit_usd": "5", "action": "downgrade", "downgrade_to_model": "gpt-4o-mini"},
    ):
        created = budget(s, **body)
        print(f"  {created['scope_type']:<13} {created.get('scope_display_name') or created['scope_id']}: ${created['limit_usd']} {created['period_type']} -> {created['action']}")
    by_key = expect(s.get("/budgets", params={"scope_type": "api_key", "scope_id": key["id"]}))["items"]
    print(f"  budgets on key {key['key_prefix']}…: {len(by_key)}")

    step("6. Runaway hold on a session")
    session_id = f"session-{uuid.uuid4().hex[:6]}"
    agent = data_plane()
    hold = expect(s.post("/budgets/runaway-holds", json={"subject_type": "session", "subject_id": session_id, "minutes": 10, "reason": "looping agent"}))
    held = expect(agent.get("/budgets/check", params={"session_id": session_id}))
    print(f"  check while held: allowed={held['allowed']} reason={held.get('reason')}")
    check(not held["allowed"], "a held session must not be allowed")
    expect(s.post(f"/budgets/runaway-holds/{hold['id']}/release"))
    after = expect(agent.get("/budgets/check", params={"session_id": session_id}))
    print(f"  after release: allowed={after['allowed']}")

    step("7. Tags: a taxonomy for attribution")
    n = suffix()
    tag = expect(s.post("/tags", json={"category": "cost_center", "key": "team", "value": f"support-{n}", "description": "Support org"}))
    on_exit("delete tag", lambda: s.delete(f"/tags/{tag['id']}"))
    rule = expect(
        s.post(
            "/tags/auto-rules",
            json={"name": f"support workflows {n}", "match_type": "prefix", "match_field": "feature_tag", "match_pattern": "support-", "tag_key": "team", "tag_value": f"support-{n}"},
        )
    )
    on_exit("delete auto-tag rule", lambda: s.delete(f"/tags/auto-rules/{rule['id']}"))
    sim = expect(s.post("/tags/auto-rules/simulate", json={"fields": {"feature_tag": workflow}}))
    print(f"  {workflow} would be tagged {sim['applied_tags']}; spend by tag shows up in chargeback (42)")


if __name__ == "__main__":
    run(main)
