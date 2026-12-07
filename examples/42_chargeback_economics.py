"""
42 · Chargeback and unit economics: who pays for which workflow, and what a run costs.

  1. Send some priced traffic for a workflow through the gateway.
  2. Chargeback report for this month by feature tag (workflow), then by API key.
  3. Cost centers (Support, Platform) and chargeback rules that split the workflow's
     cost 60/40; the cost-center report shows billable, assigned and unassigned spend.
     Export the report as JSON (CSV works too) for finance.
  4. Unit economics of one run (cost, tokens, cost per outcome) and the top workflows
     by cost.
  5. Roll-ups: budget roll-up for the workspace and the organization's finance summary.

Docs: docs/finops/chargeback.mdx, docs/finops/attribution.mdx, docs/observability/economics.mdx
Dashboard: FinOps › Chargeback, Economics (/analytics/economics)
"""

from __future__ import annotations

from datetime import date

from _common import (
    ensure_chat_route,
    expect,
    management,
    on_exit,
    price_example_model,
    run,
    send_traffic,
    step,
    suffix,
)


def main() -> None:
    s = management()
    workflow = f"invoice-assistant-{suffix()}"
    period = date.today().strftime("%Y-%m")

    step("1. Priced traffic for a workflow")
    price_example_model()
    route = ensure_chat_route()
    run_ids = send_traffic(route["alias"], workflow, count=3)
    print(f"  {len(run_ids)} runs for {workflow}")

    step(f"2. Chargeback report for {period}")
    for dimension in ("feature_tag", "api_key"):
        report = expect(s.get("/billing/chargeback-report", params={"period": period, "dimension": dimension}))
        rows = report["items"][0]["breakdown"] if report["items"] else []
        print(f"  by {dimension}: {len(rows)} row(s)")
        for row in rows[:3]:
            print(f"    {row.get('dimension_key') or '(untagged)'}: ${row.get('total_cost_usd', row.get('cost_usd'))}")
    # The Exceptions tab: rows not allocated to a cost center or not covered by a budget,
    # costliest first. Totals still cover the whole month.
    exc = expect(s.get("/billing/chargeback-report", params={"period": period, "dimension": "feature_tag", "exceptions_only": "true", "sort": "cost_usd", "dir": "desc"}))
    exc_rows = exc["items"][0]["breakdown"] if exc["items"] else []
    print(f"  exceptions (unallocated or unbudgeted): {len(exc_rows)} row(s), costliest first")

    step("3. Cost centers and a 60/40 split")
    centers = []
    for name, code in (("Support", f"SUP-{suffix()}"), ("Platform", f"PLT-{suffix()}")):
        cc = expect(s.post("/billing/cost-centers", json={"name": f"{name} {code[-6:]}", "code": code}))
        on_exit(f"delete cost center {name}", lambda cid=cc["id"]: s.delete(f"/billing/cost-centers/{cid}"))
        centers.append(cc)
    for cc, weight in zip(centers, ("0.6", "0.4"), strict=True):
        rule = expect(
            s.post(
                "/billing/chargeback-rules",
                json={"dimension": "feature_tag", "dimension_value": workflow, "cost_center_id": cc["id"], "allocation_type": "shared_weight", "weight": weight},
            )
        )
        on_exit("delete chargeback rule", lambda rid=rule["id"]: s.delete(f"/billing/chargeback-rules/{rid}"))
        print(f"  {workflow} -> {cc['name']} at {weight} ({rule['status']})")
    cc_report = expect(s.get("/billing/chargeback-report/cost-centers", params={"period": period}))
    print(f"  billable ${cc_report['total_billable_usd']}, assigned ${cc_report['assigned_usd']}, unassigned ${cc_report['unassigned_usd']}")
    for row in cc_report["rows"]:
        if row["name"] in {c["name"] for c in centers}:
            print(f"    {row['name']}: ${row['total_usd']} (rules ${row['direct_usd']}, shared ${row['shared_usd']})")
    exported = expect(s.get("/billing/chargeback-report/export", params={"period": period, "dimension": "feature_tag", "format": "json"}))
    print(f"  export: {len(exported['breakdown'])} row(s)")

    step("4. Unit economics")
    econ = expect(s.get(f"/analytics/economics/{run_ids[0]}"))
    models = ", ".join(f"{m['provider']}/{m['model']} ${m['cost_usd']}" for m in econ["cost_by_model"])
    print(f"  run {run_ids[0][:8]}: ${econ['total_cost_usd']} ({models}); retries ${econ['retry_cost']}")
    top = expect(s.get("/analytics/workflows/top", params={"metric": "cost", "limit": 3}))
    for item in top["items"]:
        print(f"  top: {item['feature_tag']}: {item['run_count']} runs, ${item['total_cost_usd']} total, p95 ${item['p95_cost_usd']}/run")

    step("5. Roll-ups")
    rollup = expect(s.get("/budgets/rollup", params={"scope": "workspace"}))
    print(f"  budgets: {rollup['active_budget_count']} active, ${rollup['current_spend_usd']} of ${rollup['limit_usd']}")
    org = expect(s.get("/org/finance"))
    print(f"  org: ${org['org_spend_30d_usd']} in 30 days across {len(org['workspaces'])} workspace(s); ledger {org['ledger_readiness_status']}")


if __name__ == "__main__":
    run(main)
