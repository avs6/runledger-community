"""
23 · Providers, pricing and the model catalog.

  1. List the price table: per-model input/output prices per 1M tokens (global defaults
     plus workspace overrides).
  2. Price a model the workspace uses (here the example route's model): a workspace
     price, effective now. Calls made from then on are costed with it.
  3. Send a gateway call and read the cost recorded on its run.
  4. Model catalog (Gateway › Models): a model card with capabilities and context
     window — create, read, update, see its governance (routes, budgets, policies that
     reference it), delete.

Prices for calls that were already recorded can be recomputed with
POST /providers/reprice {"provider": ..., "model": ...}.

Docs: docs/finops/pricing.mdx, docs/gateway/providers.mdx, docs/administration/ai-hub.mdx
Dashboard: /gateway?tab=providers, /gateway?tab=catalog
"""

from __future__ import annotations

from datetime import UTC, datetime

from _common import (
    EXAMPLE_MODEL,
    EXAMPLE_PROVIDER,
    chat,
    check,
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

    step("1. The price table")
    prices = expect(s.get("/providers/pricing"))["items"]
    print(f"  {len(prices)} priced model(s) visible to this workspace")
    for p in prices[:3]:
        print(f"    {p['provider']}/{p['model']}: ${p['input_cost_per_1m']} in, ${p['output_cost_per_1m']} out per 1M")

    step(f"2. A workspace price for {EXAMPLE_PROVIDER}/{EXAMPLE_MODEL}")
    price = expect(
        s.post(
            "/providers/pricing",
            json={
                "provider": EXAMPLE_PROVIDER,
                "model": EXAMPLE_MODEL,
                "input_cost_per_1m": "0.50",
                "output_cost_per_1m": "1.50",
                "display_name": "Example self-hosted model",
                "effective_from": datetime.now(UTC).isoformat(),
            },
        )
    )
    on_exit("delete price", lambda: s.delete(f"/providers/pricing/{price['id']}"))
    print(f"  priced from {price['effective_from']} (workspace {price['workspace_id']})")

    step("3. A gateway call, costed")
    route = ensure_chat_route()
    workflow = f"pricing-example-{suffix()}"
    expect(chat(gateway(), route["alias"], "Price me", cache=False, metadata={"workflow": workflow}), 200)
    runs = wait_for(lambda: s.get("/runs", params={"feature_tag": workflow}).json().get("items"), timeout=30)
    check(runs, f"no run recorded for {workflow}")
    detail = expect(s.get(f"/runs/{runs[0]['id']}"))
    print(f"  run {runs[0]['id'][:8]}: {detail['total_input_tokens']} in / {detail['total_output_tokens']} out = ${detail['total_cost_usd']}")
    check(detail["total_cost_usd"] not in (None, "0"), "the run should be costed with the new price")

    step("4. Model catalog: a model card")
    card = expect(
        s.post(
            "/hub/models",
            json={
                "name": f"support-llm-{suffix()}",
                "provider": EXAMPLE_PROVIDER,
                "description": "Approved for support workflows",
                "capabilities": ["chat", "tools"],
                "context_window": 128000,
                "tags": ["support"],
            },
        )
    )
    on_exit("delete model card", lambda: s.delete(f"/hub/models/{card['id']}"))
    expect(s.put(f"/hub/models/{card['id']}", json={"description": "Approved for support and billing", "is_featured": True}))
    got = expect(s.get(f"/hub/models/{card['id']}"))
    print(f"  {got['name']} ({got['provider']}): {got['description']}, featured={got['is_featured']}")
    gov = expect(s.get(f"/hub/models/{card['id']}/governance"))
    print(f"  governance: {sorted(gov)[:6]}")
    print(f"  catalog size: {len(expect(s.get('/hub/models'))['items'])}")


if __name__ == "__main__":
    run(main)
