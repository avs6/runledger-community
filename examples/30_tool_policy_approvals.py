"""
30 · Tool policies and approvals: block, hold for a human, approve, resume.

  1. Impact preview: what each draft policy would have done to the last 7 days of tool
     calls (POST /tool-policies/simulate-impact), before saving anything.
  2. Save the policies: `shell` blocked, `wire_transfer` needs approval.
  3. The runtime check an agent (or the Python SDK, before every tool call) makes with
     its API key: GET /tools/check/{tool} → 403 for a blocked tool; for a held tool,
     403 plus X-RunLedger-Approval-Id.
     POST /policies/check answers the same question for a whole request (tool, model,
     budget) without side effects when dry_run is true.
  4. The gateway holds a request that offers `wire_transfer` to the model and strips
     `shell` from tools[]; the response carries the approval id.
  5. A reviewer (the signed-in user, a different identity from the API key that asked)
     approves it; the request is resubmitted with metadata["runledger.approval_id"] and
     goes through. Approvals are single-decision: a second decision is refused.
  6. The audit trail for that approval.
  7. A streamed request is buffered when a rule needs the whole answer: `refund` is
     blocked only when its arguments contain a large amount, so the gateway calls the
     model without streaming, checks the tool call, then sends the allowed answer as SSE
     (X-RunLedger-Stream: buffered). A matching call would get 451 instead.

Docs: docs/governance/tool-governance.mdx, docs/governance/approvals.mdx,
      docs/governance/policy-dry-run.mdx · Dashboard: Tool Governance (/tool-registry), Governance › Approvals
"""

from __future__ import annotations

from _common import (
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

TOOL = {"type": "object", "properties": {"amount": {"type": "number"}}}


def main() -> None:
    s = management()
    agent = data_plane()
    n = suffix()
    wire, shell, refund = f"wire_transfer_{n}", f"shell_{n}", f"refund_{n}"
    policies = [
        {"name": f"wire transfers need approval {n}", "tool_name": wire, "action": "require_approval", "priority": 10},
        {"name": f"no shell {n}", "tool_name": shell, "action": "block", "priority": 20},
        {
            "name": f"no large refunds {n}",
            "tool_name": refund,
            "action": "block",
            "condition_type": "argument_contains",
            "condition_config": {"key": "amount", "value": "10000"},
            "priority": 30,
        },
    ]

    step("1. Impact preview (last 7 days)")
    for draft in policies:
        impact = expect(s.post("/tool-policies/simulate-impact", json={"days": 7, "policy": draft}))
        print(f"  {draft['name']}: {impact['calls_replayed']} calls replayed, {impact['newly_blocked']} blocked, {impact['newly_held']} held")

    step("2. Save the policies")
    for p in policies:
        created = expect(s.post("/tool-policies", json=p))
        on_exit(f"delete policy {p['name']}", lambda pid=created["id"]: s.delete(f"/tool-policies/{pid}"))
    print(f"  saved {len(policies)} policies")

    step("3. Runtime checks with the workspace API key")
    blocked = agent.get(f"/tools/check/{shell}")
    print(f"  {shell}: {blocked.status_code} {blocked.json().get('detail')}")
    check(blocked.status_code == 403, "shell should be blocked")
    held = agent.get(f"/tools/check/{wire}")
    print(f"  {wire}: {held.status_code}, approval {held.headers.get('x-runledger-approval-id')}")
    dry = expect(agent.post("/policies/check", json={"tool_name": wire, "dry_run": True}))
    print(f"  /policies/check (dry run): allowed={dry['allowed']} decision={dry['decision']} policy={dry.get('tool_policy_name')}")

    step("4. The gateway holds a request that offers the tool")
    route = ensure_chat_route()
    gw = gateway()
    body = {
        "model": route["alias"],
        "messages": [{"role": "user", "content": "Pay invoice 42"}],
        "tools": [
            {"type": "function", "function": {"name": wire, "parameters": TOOL}},
            {"type": "function", "function": {"name": shell, "parameters": {"type": "object"}}},
        ],
        "cache": False,
    }
    hold = gw.post("/gateway/chat/completions", json=body)
    approval_id = hold.headers.get("x-runledger-approval-id")
    print(f"  {hold.status_code}: held for approval {approval_id}")
    check(approval_id, f"the gateway should hold the request ({hold.status_code} {hold.text[:200]})")

    step("5. A reviewer approves; the request goes through")
    pending = expect(s.get(f"/approvals/{approval_id}"))
    print(f"  {pending['request_type']} requested by {pending['requested_by']}: {pending['status']}")
    decided = expect(s.put(f"/approvals/{approval_id}/approve", json={"note": "Invoice 42 verified"}))
    print(f"  approved by {decided['decided_by']}")
    again = s.put(f"/approvals/{approval_id}/deny", json={"note": "too late"})
    print(f"  a second decision -> {again.status_code}")
    resumed = gw.post("/gateway/chat/completions", json={**body, "metadata": {"runledger.approval_id": approval_id}})
    print(f"  resubmitted with the approval id -> {resumed.status_code} ({resumed.headers.get('x-runledger-decision')})")
    check(resumed.status_code == 200, f"the approved request should go through: {resumed.text[:200]}")

    step("6. Audit trail for the approval")
    trail = expect(s.get("/audit/events", params={"target_type": "approval", "target_id": approval_id}))
    for event in reversed(trail["items"]):
        print(f"  #{event['seq']} {event['action']:<22} by {event['actor_label']}")

    step("7. A streamed request with an argument-only block is buffered")
    streamed = gw.post(
        "/gateway/chat/completions",
        json={
            "model": route["alias"],
            "messages": [{"role": "user", "content": "Refund order 7"}],
            "tools": [{"type": "function", "function": {"name": refund, "parameters": TOOL}}],
            "stream": True,
            "cache": False,
        },
    )
    print(
        f"  {streamed.status_code} {streamed.headers.get('content-type')}, "
        f"x-runledger-stream={streamed.headers.get('x-runledger-stream')}"
    )
    print(f"  reason: {streamed.headers.get('x-runledger-stream-buffered-reason')}")
    check(streamed.status_code == 200, f"the buffered stream should be served: {streamed.text[:200]}")
    check(streamed.headers.get("x-runledger-stream") == "buffered", "the stream should be buffered")
    check(streamed.text.rstrip().endswith("data: [DONE]"), "a buffered stream still ends with [DONE]")


if __name__ == "__main__":
    run(main)
