"""
62 · Build: the playground and vector stores.

Playground (Build › Playground) — try prompts against your gateway routes before you
ship them; every call goes through the gateway and is costed like production traffic.
  1. List the route aliases the playground can use.
  2. A playground session with a system prompt; send a message in it.
  3. Compare two aliases on the same prompt side by side; read the history.

Vector stores (Build › Vector stores) — register the collections your RAG workflows
search, so their queries and cost show up next to the rest of the workflow.
  4. Register a collection (name, backing Qdrant collection, embedding model, distance),
     edit it, read its stats and recent queries, delete it.
  5. Sync it and run a search test. These need the Qdrant and embedding services from
     the full compose stack; without them the example says so and moves on.

Docs: docs/agentic/playground.mdx, docs/agentic/vector-stores.mdx
Dashboard: /playground, /vector-stores
"""

from __future__ import annotations

from _common import check, ensure_chat_route, expect, management, on_exit, run, step, suffix


def main() -> None:
    s = management()

    step("1. Aliases available to the playground")
    a, b = ensure_chat_route(), ensure_chat_route()
    aliases = [m["alias"] for m in expect(s.get("/playground/models"))["items"]]
    print(f"  {len(aliases)} alias(es), including {a['alias']} and {b['alias']}")
    check(a["alias"] in aliases, "the new route should be available in the playground")

    step("2. A session and a message")
    session = expect(s.post("/playground/sessions", json={"name": f"triage tone {suffix()}", "system_prompt": "You are a calm support agent.", "mode": "conversation"}))
    on_exit("delete playground session", lambda: s.delete(f"/playground/sessions/{session['id']}"))
    sent = expect(s.post("/playground/send", json={"model": a["alias"], "user_prompt": "My order is late.", "session_id": session["id"], "system_prompt": "You are a calm support agent."}))
    print(f"  {a['alias']}: {sent['response_text']!r} ({sent['status']}, {sent['latency_ms']} ms, ${sent['cost_usd']})")
    check(sent["status"] == "completed", f"playground call failed: {sent.get('error')}")

    step("3. Compare two aliases")
    cmp = expect(s.post("/playground/compare", json={"models": [a["alias"], b["alias"]], "user_prompt": "Summarise: card declined twice.", "session_id": session["id"]}))
    for r in cmp["results"]:
        print(f"  {r['model']}: {r['response_text']!r} {r['latency_ms']} ms, ${r['cost_usd']}")
    history = expect(s.get("/playground/history"))
    print(f"  history: {len(history.get('items', history) if isinstance(history, dict) else history)} request(s)")

    step("4. Register a vector store")
    coll = expect(
        s.post(
            "/vector-stores",
            json={
                "name": f"help-centre-{suffix()}",
                "description": "Help-centre articles for the support workflow",
                "qdrant_collection": f"help_centre_{suffix()}",
                "embedding_model": "text-embedding-3-small",
                "dimensions": 1536,
                "distance_metric": "cosine",
            },
        )
    )
    on_exit("delete vector store", lambda: s.delete(f"/vector-stores/{coll['id']}"))
    expect(s.put(f"/vector-stores/{coll['id']}", json={"description": "Help-centre articles (EN)"}))
    got = expect(s.get(f"/vector-stores/{coll['id']}"))
    print(f"  {got['name']} -> qdrant:{got['qdrant_collection']} ({got['embedding_model']}, {got['distance_metric']})")
    stats = s.get(f"/vector-stores/{coll['id']}/stats")
    queries = expect(s.get(f"/vector-stores/{coll['id']}/queries"))
    print(f"  stats -> {stats.status_code}; {len(queries.get('items', queries) if isinstance(queries, dict) else queries)} recent quer(ies)")

    step("5. Sync and search test")
    sync = s.post(f"/vector-stores/{coll['id']}/sync")
    if sync.status_code >= 400:
        print(f"  sync -> {sync.status_code}: {sync.json().get('detail')} (needs Qdrant from the full stack)")
        return
    hits = s.post(f"/vector-stores/{coll['id']}/search-test", json={"query": "refund policy", "top_k": 3})
    print(f"  search test -> {hits.status_code}: {str(hits.json())[:160]}")


if __name__ == "__main__":
    run(main)
