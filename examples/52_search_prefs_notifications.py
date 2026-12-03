"""
52 · Working in the dashboard from code: search, saved views, settings, notifications
and the first-run checklist (all per signed-in user).

  1. First-run checklist: which setup steps this workspace has done (a workflow,
     traffic, a budget, …), with the evidence and where to do the rest.
  2. Search (the ⌘K palette): one query across workflows, runs, prompts, routes, …;
     paged, with counts per type.
  3. Saved views and pinned filters (preferences): create, rename, list, delete.
  4. Display settings that follow the user to every browser (density, time format).
  5. Notifications: the feed mixes alert firings, approvals, guardrail alerts and budget
     breaches (per role); an approval request lands in the reviewer's feed; read the
     unread count, mark it read, mark it unread again.
  6. Bulk actions are reversible: archive two workflows, then undo (restore).

Docs: docs/observability/power-user.mdx, docs/governance/notification-centre.mdx,
      docs/observability/onboarding.mdx · Dashboard: ⌘K search, the notification bell, Admin › Onboarding
"""

from __future__ import annotations

from _common import check, data_plane, expect, management, on_exit, run, step, suffix


def main() -> None:
    s = management()
    n = suffix()

    step("1. First-run checklist")
    checklist = expect(s.get("/onboarding/checklist"))
    print(f"  {checklist['completed']}/{checklist['total']} done ({checklist['pct']}%)")
    for item in checklist["steps"]:
        print(f"  [{'x' if item['done'] else ' '}] {item['title']}: {item['evidence']}")

    step("2. Search")
    workflows = []
    for i in range(2):
        wf = expect(s.post("/workflows", json={"name": f"Search demo {n} {i}", "feature_tag": f"search-demo-{n}-{i}"}))
        on_exit("delete workflow", lambda wid=wf["id"]: s.delete(f"/workflows/{wid}"))
        workflows.append(wf)
    page = expect(s.get("/search", params={"q": f"search demo {n}", "limit": 1, "offset": 0}))
    print(f"  {page['total']} hit(s) {page['counts']}")
    for hit in page["items"]:
        print(f"  [{hit['type']}] {hit['title']} -> {hit['href']}")
    check(page["total"] >= 2, "both workflows should be found")
    nxt = expect(s.get("/search", params={"q": f"search demo {n}", "limit": 1, "offset": 1}))
    print(f"  page 2: {[h['title'] for h in nxt['items']]}")

    step("3. Saved views and pinned filters")
    query = "status=failed&search=refund"
    view = expect(s.post("/preferences", json={"kind": "saved_view", "scope": "runs", "name": f"Failed refunds {n}", "value": {"query": query}}))
    on_exit("delete saved view", lambda: s.delete(f"/preferences/{view['id']}"))
    pin = expect(s.post("/preferences", json={"kind": "pinned_filter", "scope": "runs", "name": f"refund {n}", "value": {"query": query}}))
    on_exit("delete pinned filter", lambda: s.delete(f"/preferences/{pin['id']}"))
    renamed = expect(s.patch(f"/preferences/{view['id']}", json={"name": f"Failed refunds (team) {n}"}))
    mine = expect(s.get("/preferences", params={"scope": "runs"}))
    items = mine["items"] if isinstance(mine, dict) else mine
    print(f"  {renamed['name']} -> /runs?{query}; {len(items)} preference(s) on Runs")

    step("4. Display settings")
    before = expect(s.get("/preferences/settings"))
    on_exit("restore settings", lambda: s.put("/preferences/settings", json=before))
    after = expect(s.put("/preferences/settings", json={"density": "compact", "time_format": "absolute"}))
    print(f"  {before} -> {after}")

    step("5. Notifications")
    # An agent asks for a tool that needs approval: the reviewer gets a notification.
    tool = f"export_customers_{n}"
    policy = expect(s.post("/tool-policies", json={"name": f"exports need approval {n}", "tool_name": tool, "action": "require_approval"}))
    on_exit("delete policy", lambda: s.delete(f"/tool-policies/{policy['id']}"))
    held = data_plane().get(f"/tools/check/{tool}")
    approval_id = held.headers.get("x-runledger-approval-id")
    check(approval_id, "the tool check should open an approval")
    on_exit("deny the example approval", lambda: s.put(f"/approvals/{approval_id}/deny", json={"note": "example clean-up"}))
    feed = expect(s.get("/notifications", params={"unread_only": "true", "limit": 10}))
    print(f"  {feed['unread']} unread from {feed['sources']}")
    # Sources: alert firings, approvals, guardrail alerts and budget breaches (by role).
    by_kind: dict[str, int] = {}
    for item in feed["items"]:
        by_kind[item["kind"]] = by_kind.get(item["kind"], 0) + 1
    print(f"  unread by source: {by_kind or 'none'}")
    for item in feed["items"][:3]:
        print(f"  - [{item['kind']}/{item['severity']}] {item['title']}: {item['body']}")
    ours = [i for i in feed["items"] if approval_id in str(i)]
    check(ours, "the approval request should be in the reviewer's feed")
    marked = expect(s.post("/notifications/read", json={"ids": [ours[0]["id"]]}))
    print(f"  marked {marked['marked']} read; {marked['unread']} unread left")
    expect(s.delete(f"/notifications/{ours[0]['id']}/read"), 200, 204)
    print(f"  marked unread again: {expect(s.get('/notifications/unread-count'))['unread']} unread")

    step("6. Bulk archive and undo")
    ids = [w["id"] for w in workflows]
    done = expect(s.post("/workflows/bulk", json={"ids": ids, "action": "archive"}))
    undo = expect(s.post("/workflows/bulk", json={"ids": done["updated"], "action": "restore"}))
    print(f"  archived {len(done['updated'])}, restored {len(undo['updated'])}")


if __name__ == "__main__":
    run(main)
