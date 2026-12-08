"""
63 · Optimization: cheaper requests through the gateway, memory for agents, and the
flywheel that learns which optimizations hold your quality bar.

Everything here goes through the public API and the gateway with your own credentials.
The optimization services behind them (context compiler, router, memory,
knowledge graph, flywheel) are internal: they listen on cluster-only ports with an
internal token, and you never call them directly.

  1. Intelligent routing: a route with intelligent_routing_enabled and a routing_config
     that maps complexity tiers (cheap / mid / frontier) to aliases. A simple request is
     classified and served by the cheap tier; the decision trace says why. (Per request:
     "intelligent_routing": true.) Without the router service it falls back to a
     built-in heuristic.
  2. Context compiler: context_compiler_enabled on the route (or "context_compiler": true
     per request) runs dedup → Headroom compression → rerank/prune → compaction → token
     budget, plus the opt-in stages "skills" (inject matched skills) and tool filtering
     set in context_compiler_config.stages. Headroom is configured under
     context_compiler_config.headroom; the route preview shows what it does to a sample
     (tokens before and after, the decision's headroom object) and /analytics/savings
     reports what it saved on recorded traffic (64_headroom.py walks Headroom alone through
     the gateway). Fail-open: without the compiler service
     the request is served unchanged and the trace has no compiler entry.
  3. Agent memory (the cognitive layer's public face): store, search and list memories
     for an agent, scoped to your workspace.
  4. Optimization opportunities and the what-if simulator over your own traffic.
  5. The flywheel: set the quality SLA, let it change Headroom ("headroom" in the action
     space; it must hold 95% of uncompressed quality), run the loop over recorded traffic,
     review its recommendations (apply / dismiss / rollback them under Optimization › Flywheel).

Docs: docs/optimization.mdx, docs/optimization/intelligent-routing.mdx,
      docs/optimization/context-compiler.mdx, docs/optimization/headroom.mdx, docs/finops/cost-savings.mdx,
      docs/optimization/tool-filtering.mdx, docs/optimization/cognitive-layer.mdx,
      docs/optimization/flywheel.mdx, docs/observability/optimization-simulator.mdx
Dashboard: Optimization (/optimization-opportunities: Opportunities, Simulator), /gateway (routes)
"""

from __future__ import annotations

from _common import (
    chat,
    check,
    ensure_chat_route,
    expect,
    gateway,
    management,
    on_exit,
    run,
    send_traffic,
    step,
    suffix,
    wait_for,
)

TOOLS = [
    {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object"}}}
    for name, desc in [
        ("lookup_order", "Look up an order by id"),
        ("issue_refund", "Refund an order"),
        ("get_weather", "Weather forecast for a city"),
        ("translate_text", "Translate text between languages"),
    ]
]


def decision_for(s, workflow: str) -> dict:
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": workflow}).json().get("items"), timeout=30)
    check(runs, f"no run for {workflow}")
    return expect(s.get(f"/gateway/runs/{runs[0]['id']}/decision"))["decision"]


def main() -> None:
    s = management()
    gw = gateway()

    step("1. Intelligent routing")
    cheap = ensure_chat_route()
    frontier = ensure_chat_route()
    smart = ensure_chat_route(
        intelligent_routing_enabled=True,
        routing_config={"tiers": {"cheap": cheap["alias"], "mid": cheap["alias"], "frontier": frontier["alias"]}},
    )
    workflow = f"routing-example-{suffix()}"
    resp = chat(gw, smart["alias"], "What are your opening hours?", cache=False, metadata={"feature_tag": workflow})
    expect(resp, 200)
    ir = decision_for(s, workflow).get("intelligent_routing") or {}
    print(f"  asked for {smart['alias']}, served by {ir.get('alias')}: {ir.get('reason')} (effort {ir.get('reasoning_effort')})")
    check(ir.get("alias") == cheap["alias"], "a simple request should go to the cheap tier")

    step("2. Context compiler (with tool filtering and Headroom)")
    compiled = ensure_chat_route(
        context_compiler_enabled=True,
        context_compiler_config={
            "token_threshold": 0,
            "stages": {"dedup": True, "rerank": True, "compaction": True, "skills": True, "tool_filter": True},
            # Headroom: cache mode compresses only the newest turn, so provider prefix caches keep hitting.
            "headroom": {"enabled": True, "mode": "cache", "kompress": True, "protect_recent_turns": 2, "min_tokens": 500},
        },
    )
    tool_dump = "Which orders are late? " + str([{"order_id": f"ord_{i}", "status": "late" if i % 7 == 0 else "on_time"} for i in range(60)])
    preview = expect(s.post("/gateway/routes/preview", json={"model": compiled["alias"], "prompt": tool_dump, "include_headroom": True}))
    hr = preview.get("headroom") or {}
    print(f"  headroom preview: {hr.get('status')} ({hr.get('reason') or hr.get('mode')}), tokens {hr.get('tokens_before')} -> {hr.get('tokens_after')}")
    workflow = f"compiler-example-{suffix()}"
    history = [{"role": "user", "content": "Order A-1001 is late."}] * 3 + [{"role": "user", "content": "Can I get a refund for A-1001?"}]
    resp = gw.post(
        "/gateway/chat/completions",
        json={"model": compiled["alias"], "messages": history, "tools": TOOLS, "cache": False, "metadata": {"feature_tag": workflow}},
    )
    expect(resp, 200)
    trace = decision_for(s, workflow)
    compiler = trace.get("context_compiler")
    if compiler:
        print(f"  compiler: {compiler}")
    else:
        print("  served unchanged: the context-compiler service isn't running here (fail-open)")
    saved = expect(s.get("/analytics/savings")).get("headroom") or {}
    print(f"  recorded Headroom savings: {saved.get('tokens_saved', 0)} tokens, ${saved.get('cost_saved_usd', 0)} over {saved.get('requests_applied', 0)} request(s)")

    step("3. Agent memory")
    agent = expect(s.post("/agents", json={"name": f"support-agent-{suffix()}"}))
    on_exit("delete agent", lambda: s.delete(f"/agents/{agent['id']}"))
    for key, value in [("customer:jo:tier", "gold"), ("customer:jo:language", "Portuguese"), ("policy:refunds", "Refunds over $200 need approval")]:
        expect(s.post(f"/agents/{agent['id']}/memory", json={"key": key, "value": value, "memory_type": "long_term", "upsert": True}))
    found = expect(s.post(f"/agents/{agent['id']}/memory/search", json={"query": "refund", "memory_type": "long_term", "limit": 3}))
    print(f"  search 'refund' -> {[(m['key'], m['value']) for m in found['memories']]}")
    check(any(m["key"] == "policy:refunds" for m in found["memories"]), "the refund policy should be found")
    stats = expect(s.get(f"/agents/{agent['id']}/memory/stats"))
    print(f"  {stats['total_memories']} memories, {stats['total_size_bytes']} bytes, by type {stats['by_type']}")

    step("4. Opportunities and the what-if simulator")
    send_traffic(cheap["alias"], f"opportunity-example-{suffix()}", count=2)
    opps = expect(s.get("/analytics/optimization-opportunities"))
    print(f"  {len(opps['items'])} opportunit(ies), ${opps['total_potential_savings_usd']} potential savings")
    sim = expect(s.post("/analytics/simulate-optimization", json={"enable_cache": True, "enable_compression": True}))
    print(f"  cache + compression: {sim['affected_requests']} requests, ${sim['current_cost_usd']} -> ${sim['projected_cost_usd']} ({sim['savings_pct']}%), quality risk {sim['quality_risk']}")

    step("5. The flywheel")
    before = expect(s.get("/gateway/flywheel/settings"))
    keep = {k: before.get(k) for k in ("enabled", "apply_mode", "min_quality", "segment_by", "action_space")}
    on_exit("restore flywheel settings", lambda: s.put("/gateway/flywheel/settings", json=keep))
    actions = sorted(set(before.get("action_space") or []) | {"headroom"})
    settings = expect(s.put("/gateway/flywheel/settings", json={"enabled": True, "apply_mode": "approval", "min_quality": 0.85, "segment_by": "outcome_type", "action_space": actions}))
    print(f"  SLA: quality >= {settings['min_quality']}, mode {settings['apply_mode']}, segments by {settings['segment_by']}, may change {settings['action_space']}")
    result = s.post("/gateway/flywheel/run")
    if result.status_code == 503:
        print(f"  run: {result.json()['detail']} (the flywheel service runs in the full compose stack)")
    else:
        print(f"  run -> {result.status_code}: {str(expect(result, 200, 202))[:160]}")
    recs = expect(s.get("/gateway/flywheel/recommendations", params={"status": "pending"}))
    print(f"  {recs['total']} pending recommendation(s)")


if __name__ == "__main__":
    run(main)
