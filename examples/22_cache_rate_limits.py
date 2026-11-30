"""
22 · Caching and rate limits at the gateway.

  1. Exact-match cache: the same request twice — the second is answered from the cache
     (X-RunLedger-Cache: exact) with no provider call. "cache": false bypasses it.
  2. Semantic cache: turn it on per route (semantic_cache_enabled) or per request
     ("semantic_cache": true) so paraphrases can hit too. It needs the semantic-cache
     service; when that isn't running the gateway fails open and the decision trace says
     semantic=miss/off.
  3. Response-cache settings: the workspace's cache profile (TTL, size, similarity
     threshold, the models it applies to; one per workspace), plus its hit stats.
  4. Per-user rate limit on a route: per_user_rpm_limit=2, then three calls from the same
     end user (X-RunLedger-End-User-Id) — the third gets 429 with Retry-After.
  5. The rate-limit overview for the workspace.

Docs: docs/gateway/caching.mdx, docs/optimization/semantic-cache.mdx,
      docs/gateway/runtime-controls.mdx · Dashboard: /gateway?tab=cache, /gateway?tab=rate-limits
"""

from __future__ import annotations

from _common import chat, check, ensure_chat_route, expect, gateway, management, on_exit, run, step, suffix


def main() -> None:
    s = management()
    gw = gateway()

    step("1. Exact-match cache")
    route = ensure_chat_route(semantic_cache_enabled=True)
    question = f"How much parental leave do employees get? ({suffix()})"
    miss = chat(gw, route["alias"], question)
    hit = chat(gw, route["alias"], question)
    bypass = chat(gw, route["alias"], question, cache=False)
    for label, r in [("first", miss), ("second", hit), ("cache=false", bypass)]:
        expect(r, 200)
        print(f"  {label:<12} X-RunLedger-Cache={r.headers.get('x-runledger-cache', '-'):<6} {r.headers.get('x-runledger-decision')}")
    check(hit.headers.get("x-runledger-cache") == "exact", "the repeat should be an exact cache hit")
    check(not bypass.headers.get("x-runledger-cache"), "cache=false should skip the cache")

    step("2. Semantic cache (paraphrase)")
    para = chat(gw, route["alias"], "What's the parental leave allowance for staff?", semantic_cache=True)
    expect(para, 200)
    print(f"  paraphrase: cache={para.headers.get('x-runledger-cache', 'miss')} ({para.headers.get('x-runledger-decision')})")

    step("3. Response-cache settings")
    # One cache profile per workspace: create it if missing, otherwise edit it (and put
    # the old values back on exit).
    existing = expect(s.get("/response-cache"))
    profiles = existing["items"] if isinstance(existing, dict) else existing
    if profiles:
        cfg = profiles[0]
        before = {k: cfg[k] for k in ("ttl_seconds", "similarity_threshold", "scope_models")}
        on_exit("restore cache profile", lambda: s.put(f"/response-cache/{cfg['id']}", json=before))
    else:
        cfg = expect(s.post("/response-cache", json={"name": "workspace cache"}))
        on_exit("delete cache profile", lambda: s.delete(f"/response-cache/{cfg['id']}"))
    expect(
        s.put(
            f"/response-cache/{cfg['id']}",
            json={"ttl_seconds": 7200, "similarity_threshold": 0.92, "scope_models": [route["alias"]]},
        )
    )
    got = expect(s.get(f"/response-cache/{cfg['id']}"))
    print(f"  profile {got['name']}: ttl {got['ttl_seconds']}s, threshold {got['similarity_threshold']}, models {got['scope_models']}")
    stats = expect(s.get("/response-cache/stats"))
    print(f"  stats: {stats['total_hits']} hits, {stats['total_misses']} misses, hit rate {stats['hit_rate']:.0%}, saved ${stats['total_savings_usd']}")

    step("4. Per-user rate limit on a route")
    limited = ensure_chat_route(per_user_rpm_limit=2)
    codes = []
    for i in range(3):
        r = chat(gw, limited["alias"], f"ping {i}", cache=False, headers={"X-RunLedger-End-User-Id": "user-ivan"})
        codes.append(r.status_code)
        if r.status_code == 429:
            print(f"  call {i + 1}: 429, Retry-After={r.headers.get('retry-after')}")
    print(f"  status codes: {codes}")
    check(codes[:2] == [200, 200] and codes[2] == 429, "the third call in a minute should be rate limited")

    step("5. Rate-limit overview")
    overview = expect(s.get("/gateway/rate-limits/overview"))
    print(f"  routes with limits: {overview['route_rate_limited_aliases']}; budget tiers: {len(overview['tiers'])}")


if __name__ == "__main__":
    run(main)
