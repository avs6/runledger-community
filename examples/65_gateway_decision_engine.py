"""
65 · The gateway decision engine: shadow the Rust engine, read the evidence, switch, roll back.

gateway-rs can decide the gateway preflight itself (auth, IP ACL, limits, budgets,
guardrails, route order) from the workspace's rule snapshot instead of asking the API.
Each workspace picks its engine: python (default), shadow (Python serves, Rust is
compared) or rust (Rust serves, falls back to Python for anything it cannot decide).

  1. Read the workspace's engine and its shadow evidence (GET /gateway/engine).
  2. Switch to shadow and send traffic through the gateway: an allowed call and a refusal
     (an alias with no route). Python answers; gateway-rs decides the same requests
     read-only and the two answers are compared.
  3. Read the evidence: compared requests, mismatches (must be 0), fallbacks per reason and
     the Rust decision time (p50 / p99).
  4. Switch to rust if the evidence allows it (a 409 says why not), send the same traffic
     and see it counted as Rust-served.
  5. Roll back: the workspace's original engine is restored on exit — the same switch,
     no redeploy.

Docs: docs/gateway/decision-engine.mdx
Dashboard: /gateway (Advanced › Decision engine), /system-status (Gateway decision engine)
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
    step,
    suffix,
    wait_for,
)


def show(stats: dict) -> None:
    w = stats["window"]
    print(
        f"  last {stats['window_days']} days: compared={w['shadow_compared']} mismatches={w['shadow_mismatches']} "
        f"rust_served={w['rust_served']} fallbacks={w['fallbacks']} {w['fallback_reasons'] or ''}"
    )
    print(
        f"  decision time p50={w['overhead_p50_ms']} ms p99={w['overhead_p99_ms']} ms (target ≤ {stats['overhead_target_ms']} ms)"
    )
    print(f"  ready for rust: {stats['ready_for_rust']}")


def main() -> None:
    s = management()
    gw = gateway()

    step("1. The workspace's engine")
    state = expect(s.get("/gateway/engine"))
    original = state["engine"]
    print(f"  engine: {original} (choices: {', '.join(state['engines'])})")
    show(state["stats"])
    on_exit(
        f"restore the {original} engine",
        lambda: s.put("/gateway/engine", json={"engine": original}),
    )

    step("2. Shadow: Python serves, Rust is compared")
    expect(s.put("/gateway/engine", json={"engine": "shadow"}))
    route = ensure_chat_route()
    alias = route["alias"]
    missing = f"{alias}-no-route-{suffix()}"

    def traffic() -> None:
        ok = chat(gw, alias, "Say hello in five words.", cache=False)
        print(f"  allowed call: {ok.status_code} decision={ok.headers.get('x-runledger-decision')}")
        refused = chat(gw, missing, "hi", cache=False)
        print(f"  no route: {refused.status_code} {refused.json().get('detail')}")
        check(refused.status_code == 502, "an alias with no route should be refused with 502")

    before = state["stats"]["window"]["shadow_compared"]
    traffic()

    step("3. The evidence")
    stats = wait_for(
        lambda: (
            (st := expect(s.get("/gateway/engine"))["stats"])["window"]["shadow_compared"] > before
            and st
        ),
        timeout=15,
    )
    if not stats:
        print(
            "  nothing compared: gateway-rs runs without the decision engine here (RUNLEDGER_GATEWAY_DECISION_ENGINE=off,"
        )
        print("  or no Redis / key pepper); every request is decided by the API.")
        return
    show(stats)
    if stats["window"]["shadow_mismatches"]:
        for m in stats.get("recent_mismatches") or []:
            print(f"  mismatch: {m}")
    check(
        stats["window"]["shadow_mismatches"] == 0,
        "Python and Rust disagreed: see recent_mismatches",
    )

    step("4. Switch to rust")
    resp = s.put("/gateway/engine", json={"engine": "rust"})
    if resp.status_code == 409:
        print(f"  not yet: {resp.json()['detail']}")
        return
    expect(resp)
    served = stats["window"]["rust_served"]
    traffic()
    stats = wait_for(
        lambda: (
            (st := expect(s.get("/gateway/engine"))["stats"])["window"]["rust_served"] > served
            and st
        ),
        timeout=15,
    )
    check(stats, "requests should be counted as Rust-served after the switch")
    show(stats)
    print(f"\n  rolling back to {original} on exit (the same switch)")


if __name__ == "__main__":
    run(main)
