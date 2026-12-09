"""
50 · Investigating runs: find, compare, follow a session, trace a key's footprint.

  1. Traffic: a short session (three turns, one user) and one failing run, sent with a
     dedicated API key.
  2. Runs (Runs › Runs): filter by workflow and status, stats for the filter, facets; the
     table's server-side search (q), sort and offset paging over every matching run.
  3. Requests (Runs › Requests): the request explorer, one row per model call.
  4. Compare two runs side by side; open one run's span graph and its governance view.
  5. Sessions: the session's runs and its cost over turns.
  6. Request flow (Runs › Flow): how runs move between workflows, models and tools.
  7. One API key's footprint: its runs, spend and sessions (every view filters by
     api_key_id, access_group_id and end_user_id).
  8. Generate a runbook for the failed run (what happened, what to check next).

Docs: docs/observability/runs.mdx, docs/observability/request-explorer.mdx,
      docs/observability/sessions.mdx, docs/observability/request-flow.mdx,
      docs/observability/runbooks.mdx · Dashboard: Runs (/runs: Runs, Sessions, Requests), Request Flow (/request-flow), Runbooks (/runbooks)
"""

from __future__ import annotations

from _common import (
    BASE_URL,
    check,
    dashboard,
    expect,
    management,
    on_exit,
    run,
    step,
    suffix,
    wait_for,
)
from runledger_sdk import RunLedger


def main() -> None:
    s = management()
    workflow = f"refund-agent-{suffix()}"
    session_id = f"session-{suffix()}"

    step("1. Traffic with a dedicated API key")
    key = expect(s.post("/settings/api-keys", json={"name": f"refund-agent-{suffix()}"}))
    on_exit("revoke key", lambda: s.delete(f"/settings/api-keys/{key['id']}"))
    rl = RunLedger(api_key=key["key"], base_url=BASE_URL)
    for turn, (tokens, fail) in enumerate([(300, False), (900, False), (2400, True)], start=1):
        try:
            with rl.task("refund-agent", end_user_id="user-jo", session_id=session_id, feature_tag=workflow) as task:
                task.model_call(provider="openai", model="gpt-4o-mini", input_tokens=tokens, output_tokens=80, latency_ms=600, cost_usd=str(tokens * 0.00000015))
                if fail:
                    task.tool_call(tool_name="issue_refund", tool_type="write", status="error")
                    raise RuntimeError("refund tool refused")
        except RuntimeError as exc:
            print(f"  turn {turn}: failed ({exc})")
        else:
            print(f"  turn {turn}: ok")
    rl.flush()
    runs = wait_for(
        lambda: (items := s.get("/runs", params={"feature_tag": workflow}).json()["items"]) and len(items) >= 3 and items,
        timeout=30,
    )
    check(runs, "the three runs were not recorded")

    step("2. Runs: filter, stats, facets")
    failed = expect(s.get("/runs", params={"feature_tag": workflow, "status": "failed"}))["items"]
    stats = expect(s.get("/runs/stats", params={"feature_tag": workflow}))
    print(f"  {stats['total']} runs, {stats['failed']} failed, success {stats['success_rate']}, cost ${stats['total_cost_usd']}, p95 {stats['p95_duration_ms']} ms")
    facets = expect(s.get("/runs/facets", params={"days": 1}))
    print(f"  facets available: {sorted(facets)[:6]}")
    # The key filter's picker: workload keys by name and prefix, never their secrets.
    for k in facets.get("api_keys", [])[:3]:
        print(f"  key {k['name'] or 'Unnamed key'} ({k['key_prefix']}…){' revoked' if k['revoked'] else ''}")
    # What the Runs table sends: free-text q, a sort column and offset paging (the cursor API
    # stays for live views). Sorting covers every matching run, not one loaded page.
    priciest = expect(s.get("/runs", params={"q": workflow, "sort": "total_cost_usd", "dir": "desc", "limit": 1, "offset": 0}))
    check(priciest["items"] and priciest["items"][0]["status"] == "failed", "the 2400-token failed run should be the most expensive")
    print(f"  q={workflow!r}, most expensive first: {priciest['items'][0]['id'][:8]} (${priciest['items'][0]['total_cost_usd']}, {priciest['total']} match)")

    step("3. Requests: one row per model call")
    explorer = expect(s.get("/analytics/request-explorer", params={"feature_tag": workflow, "page_size": 5}))
    rows = explorer.get("items", [])
    print(f"  {explorer.get('total', len(rows))} request(s); first: {rows[0].get('model') if rows else '-'}")

    step("4. Compare two runs; one run's graph and governance")
    ok_runs = [r for r in runs if r["status"] == "succeeded"]
    cmp = expect(s.get("/runs/compare", params={"a": ok_runs[0]["id"], "b": failed[0]["id"]}))
    print(f"  compare: {sorted(cmp)[:6]}")
    graph = expect(s.get(f"/runs/{failed[0]['id']}/graph"))
    print(f"  failed run graph: {[n['label'] for n in graph['nodes']]}")
    gov = expect(s.get(f"/runs/{failed[0]['id']}/governance"))
    print(f"  governance view: {sorted(gov)[:6]}")

    step("5. The session")
    sess = expect(s.get(f"/sessions/{session_id}"))
    turns = expect(s.get(f"/sessions/{session_id}/cost-over-turns"))
    items = turns.get("items", turns) if isinstance(turns, dict) else turns
    print(f"  session {session_id}: {len(items)} turn(s); keys {sorted(sess)[:5]}")

    step("6. Request flow")
    flow = expect(s.get("/runs/flow", params={"scope": "workspace", "limit": 20}))
    print(f"  {flow['total_runs']} runs ({flow['sampled_runs']} sampled), {len(flow['items'])} flow edge(s), mode {flow['mode']}")

    step("7. The API key's footprint")
    # Every investigation view takes api_key_id (and access_group_id, end_user_id).
    by_key = expect(s.get("/runs", params={"api_key_id": key["id"]}))["items"]
    summary = expect(s.get("/analytics/summary", params={"api_key_id": key["id"]}))
    sessions = expect(s.get("/sessions", params={"api_key_id": key["id"]}))
    print(f"  key {key['name']}: {len(by_key)} runs, {sessions['total']} session(s), summary keys {sorted(summary)[:4]}")
    check(len(by_key) >= 3, "the key's runs should be filterable by api_key_id")

    step("8. A runbook for the failed run")
    book = expect(s.post(f"/runs/{failed[0]['id']}/runbook"))
    print(f"  runbook {book['id'][:8]}: severity {book['severity']}, {len(book['summary'].get('errors', []))} error(s) summarised")
    print(f"open it: {dashboard('/runs/' + failed[0]['id'])}")


if __name__ == "__main__":
    run(main)
