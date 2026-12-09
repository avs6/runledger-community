"""
43 · Outcomes and ROI: tie each run to what it achieved.

  1. Priced traffic for a workflow through the gateway (three ticket resolutions).
  2. Record business outcomes with the SDK and the workspace API key:
     rl.outcome("ticket_resolved", success, run_id=..., value_usd=...) — the value of a
     resolved ticket (agent time saved). rl.score() adds a quality score to the run.
  3. Correct one outcome after the fact (PUT), then list them the way the ledger does:
     searched (q), sorted (sort/dir) and paged (limit, X-Total-Count) by the API.
  4. Read the results: outcome summary, ROI per workflow (value vs cost), and how
     quality scores correlate with cost.
  5. Inferred outcomes: runs nobody labelled get one from what they recorded (status,
     guardrail blocks, tool errors) a few minutes after they end; source=inferred lists them.

Docs: docs/finops/outcomes.mdx · Dashboard: Outcomes & ROI (/outcomes)
"""

from __future__ import annotations

from _common import (
    BASE_URL,
    api_key,
    check,
    ensure_chat_route,
    expect,
    management,
    on_exit,
    price_example_model,
    run,
    send_traffic,
    step,
    suffix,
    wait_for,
)
from runledger_sdk import RunLedger


def main() -> None:
    s = management()
    workflow = f"support-resolution-{suffix()}"

    step("1. Three ticket resolutions through the gateway")
    price_example_model()
    route = ensure_chat_route()
    run_ids = send_traffic(route["alias"], workflow, count=3)

    step("2. Record outcomes and quality scores (SDK)")
    rl = RunLedger(api_key=api_key(), base_url=BASE_URL)
    for run_id, resolved, score in zip(run_ids, (True, True, False), (0.9, 0.8, 0.3), strict=True):
        rl.outcome("ticket_resolved", resolved, run_id=run_id, value_usd=7.50 if resolved else 0, labels={"channel": "email"})
        rl.score("helpfulness", score, run_id=run_id, source="human")
        print(f"  run {run_id[:8]}: resolved={resolved} value=${7.50 if resolved else 0} helpfulness={score}")
    rl.flush()

    step("3. Correct one outcome, list them")
    outcomes = wait_for(
        lambda: [o for rid in run_ids for o in s.get("/outcomes", params={"run_id": rid}).json()["items"]], timeout=20
    )
    check(len(outcomes) == 3, f"expected 3 outcomes, found {len(outcomes)}")
    for o in outcomes:
        on_exit("delete outcome", lambda oid=o["id"]: s.delete(f"/outcomes/{oid}"))
    wrong = next(o for o in outcomes if not o["success"])
    fixed = expect(
        s.put(f"/outcomes/{wrong['id']}", json={"outcome_type": "ticket_resolved", "success": True, "run_id": wrong["run_id"], "value_usd": "5.00", "labels": {"channel": "email", "corrected": True}})
    )
    print(f"  corrected outcome {fixed['id'][:8]}: success={fixed['success']} value=${fixed['value_usd']}")
    ledger = s.get("/outcomes", params={"q": "ticket_resolved", "sort": "value_usd", "dir": "desc", "limit": 5})
    top = expect(ledger)["items"]
    check(top, "the ledger search should find the ticket_resolved outcomes")
    print(f"  ledger: {ledger.headers.get('x-total-count')} match 'ticket_resolved'; highest value first: " + ", ".join(f"${o['value_usd']}" for o in top))

    step("4. Summary, ROI per workflow, quality vs cost")
    summary = expect(s.get("/outcomes/summary", params={"window_days": 1}))
    for item in summary["items"]:
        print(f"  {item['outcome_type']}: {item['success_count']}/{item['count']} succeeded, value ${item['total_value_usd']}, cost ${item['total_cost_usd']}, cost per success ${item['cost_per_success_usd']}")
    roi = expect(s.get("/outcomes/workflows", params={"window_days": 1}))["items"]
    mine = [w for w in roi if w["feature_tag"] == workflow]
    check(mine, f"no ROI row for {workflow}")
    w = mine[0]
    print(f"  ROI for {workflow}: value ${w['total_value_usd']} on ${w['total_cost_usd']} of model spend (ROI x{float(w['roi']):,.0f})")
    corr = expect(s.get("/outcomes/quality-correlation"))
    buckets = corr if isinstance(corr, list) else corr.get("items", [])
    print(f"  quality vs cost: {len(buckets)} bucket(s)")

    step("5. Inferred outcomes (runs nobody labelled)")
    inferred = s.get("/outcomes", params={"source": "inferred", "limit": 5})
    items = expect(inferred)["items"]
    print(f"  {inferred.headers.get('x-total-count')} inferred outcome(s) in the last 30 days")
    for o in items:
        print(f"  run {str(o['run_id'])[:8]}: success={o['success']} from {o['labels'].get('inferred_from')}")


if __name__ == "__main__":
    run(main)
