"""
20 · Gateway routes: route an alias, call it, see why each request went where it did.

  1. Create a route: the alias clients send as "model", mapped to a provider and model
     (management call, signed-in session).
  2. Create a managed prompt with a version in "staging".
  3. Call the gateway's OpenAI-compatible endpoint with the workspace API key:
     "prompt": "name@staging" (or @prod, @3) prepends the managed prompt as the system message, and
     metadata.workflow attributes the run. The X-RunLedger-Decision header says which
     route served it and what the cache, budget and guardrail checks said.
  4. Send the same request again: served from the exact-match cache (X-RunLedger-Cache).
  5. Read the request log, the run's full decision trace and the gateway stats.

Your own apps do the same with any OpenAI SDK: base_url = <gateway>/gateway,
api_key = a workspace API key (see 11_openai_sdk).

Docs: docs/gateway/overview.mdx, docs/gateway/routing.mdx, docs/governance/prompts.mdx
Dashboard: /gateway
"""

from __future__ import annotations

import json

from _common import (
    chat,
    check,
    dashboard,
    ensure_chat_route,
    expect,
    gateway,
    management,
    on_exit,
    run,
    step,
    suffix,
    wait_for,
)


def main() -> None:
    s = management()
    workflow = f"gateway-example-{suffix()}"

    step("1. Create a route")
    route = ensure_chat_route()
    alias = route["alias"]
    print(f"  alias {alias} -> {route['provider']}:{route['target_model']} (priority {route['priority']})")
    # The Routes table searches, sorts and pages in the API (q, sort/dir, limit/offset).
    listed = s.get("/gateway/routes", params={"q": alias, "sort": "priority", "dir": "asc", "limit": 10})
    routes = expect(listed)["items"]
    check(any(r["alias"] == alias for r in routes), f"searching for {alias} should find the route")
    print(f"  {listed.headers.get('x-total-count')} route(s) match {alias!r}, lowest priority number first")

    step("2. A managed prompt version in staging (production needs an approval: 60_prompts)")
    prompt = f"support-triage-{suffix()}"
    expect(s.post("/prompts", json={"name": prompt, "description": "Triage system prompt"}))
    on_exit("delete prompt", lambda: s.delete(f"/prompts/{prompt}"))
    version = expect(
        s.post(
            f"/prompts/{prompt}/versions",
            json={"content": "You triage support tickets for RunLedger. Be brief.", "environment": "staging"},
        )
    )
    print(f"  {prompt} v{version['version']} in {version['environment']}")

    step("3. Call the gateway with a prompt ref and a workflow")
    gw = gateway()
    body = {"prompt": f"{prompt}@staging", "metadata": {"workflow": workflow}, "max_tokens": 50}
    first = chat(gw, alias, "Ticket 42: can I get a refund?", **body)
    expect(first, 200)
    print(f"  reply: {first.json()['choices'][0]['message']['content']!r}")
    print(f"  X-RunLedger-Decision: {first.headers.get('x-runledger-decision')}")

    step("4. Same request again: exact-match cache")
    second = chat(gw, alias, "Ticket 42: can I get a refund?", **body)
    expect(second, 200)
    print(f"  X-RunLedger-Cache: {second.headers.get('x-runledger-cache')}")
    check(second.headers.get("x-runledger-cache"), "the repeated request should be served from the cache")

    step("5. Request log, decision trace, stats")
    items = wait_for(
        lambda: [i for i in s.get("/gateway/requests", params={"workflow": workflow, "limit": 5}).json()["items"] if i.get("run_id")],
        timeout=30,
    )
    check(items, f"no gateway request with a run recorded for workflow {workflow}")
    for item in items:
        print(f"  request {item['status']:<10} cache={item.get('cache_hit')} decision={item.get('decision_reason')}")
    decision = expect(s.get(f"/gateway/runs/{items[-1]['run_id']}/decision"))
    print("  decision trace:", json.dumps(decision.get("decision", decision))[:400])
    stats = expect(s.get("/gateway/stats"))
    print(f"  gateway: {stats['total_requests']} requests, cache hit rate {float(stats['cache_hit_rate']) * 100:.0f}%")
    print(f"open it: {dashboard('/gateway')}")


if __name__ == "__main__":
    run(main)
