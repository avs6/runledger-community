"""
51 · Analytics and model usage: spend over time, by model, by feature and by end user.

  1. Priced gateway traffic from three end users (X-RunLedger-End-User-Id).
  2. The overview: summary, spend over time, spend by model and by feature.
  3. End users: top spenders and one user's profile (spend, runs, models).
  4. Model usage › Scorecards: cost, latency and quality per model, and one model per day.
  5. The same views scoped to one API key or access group (?api_key_id=, ?access_group_id=).

Docs: docs/observability/analytics.mdx, docs/observability/model-usage.mdx,
      docs/observability/users.mdx · Dashboard: Overview (/analytics), Model Usage (/model-usage), End Users (/analytics/users)
"""

from __future__ import annotations

from _common import (
    chat,
    check,
    ensure_chat_route,
    expect,
    gateway,
    management,
    price_example_model,
    run,
    step,
    suffix,
    wait_for,
)


def main() -> None:
    s = management()
    workflow = f"analytics-example-{suffix()}"
    users = [f"user-{suffix()}" for _ in range(3)]

    step("1. Traffic from three end users")
    price_example_model()
    route = ensure_chat_route()
    gw = gateway()
    for i, user in enumerate(users):
        for _ in range(i + 1):  # user 0: one call, user 1: two, user 2: three
            r = chat(gw, route["alias"], "Summarise my account", cache=False, metadata={"feature_tag": workflow}, headers={"X-RunLedger-End-User-Id": user})
            expect(r, 200)
    check(
        wait_for(lambda: len(s.get("/runs", params={"feature_tag": workflow}).json()["items"]) >= 6, timeout=30),
        "the six runs were not recorded",
    )

    step("2. Overview")
    summary = expect(s.get("/analytics/summary"))
    print(f"  summary: { {k: summary[k] for k in ('call_count', 'finished_runs', 'active_users') if k in summary} }")
    over_time = expect(s.get("/analytics/spend-over-time", params={"granularity": "daily"}))
    points = over_time.get("items", over_time) if isinstance(over_time, dict) else over_time
    print(f"  spend over time: {len(points)} point(s)")
    by_model = expect(s.get("/analytics/spend-by-model"))
    for m in (by_model.get("items", by_model) if isinstance(by_model, dict) else by_model)[:3]:
        print(f"  model {m.get('model')}: ${m.get('total_cost_usd', m.get('cost_usd'))}")
    by_feature = expect(s.get("/analytics/spend-by-feature"))
    rows = by_feature.get("items", by_feature) if isinstance(by_feature, dict) else by_feature
    mine = [r for r in rows if r.get("feature_tag") == workflow]
    check(mine, f"{workflow} missing from spend by feature")
    print(f"  feature {workflow}: ${mine[0]['cost_usd']} over {mine[0]['run_count']} runs")

    step("3. End users")
    top = expect(s.get("/analytics/spend-by-user", params={"limit": 10}))
    top_rows = top.get("items", top) if isinstance(top, dict) else top
    for row in [r for r in top_rows if r.get("end_user_id") in users]:
        print(f"  {row['end_user_id']}: ${row.get('total_cost_usd', row.get('cost_usd'))} over {row.get('run_count', row.get('call_count'))} runs")
    profile = expect(s.get(f"/analytics/users/{users[2]}"))
    print(f"  profile {users[2]}: ${profile['cost_usd']} over {profile['call_count']} calls, features {profile['features_used']}")

    step("4. Model scorecards")
    cards = expect(s.get("/analytics/model-scorecards"))
    card_rows = cards.get("items", cards) if isinstance(cards, dict) else cards
    for c in card_rows[:3]:
        print(f"  {c.get('provider')}/{c.get('model')}: {({k: c[k] for k in list(c)[2:6]})}")
    if card_rows:
        trend = expect(s.get("/analytics/model-score-trends", params={"model": card_rows[0]["model"]}))
        for d in trend["items"][-3:]:
            print(f"  {d['date']} {d['model']}: ${d['cost_usd']}, {d['error_rate']}% errors, quality {d['avg_quality_score']}")

    step("5. Scoped to one API key")
    me = expect(s.get("/settings/api-keys"))
    key_id = me[0]["id"]
    scoped = expect(s.get("/analytics/summary", params={"api_key_id": key_id}))
    print(f"  summary for key {me[0]['name']}: call_count={scoped.get('call_count')}")


if __name__ == "__main__":
    run(main)
