"""
24 · Gateway rule snapshot: what the gateway decides from, and how fresh it is.

  1. Status: the workspace's published rule snapshot (version, age, size, publish latency,
     whether Redis holds the same version).
  2. Change a rule (create a route) and watch the version move: every audited change is
     republished to Redis within about a second.
  3. Read the snapshot itself: its sections, and the `requires_python` markers listing what
     a snapshot reader cannot decide alone (custom guardrail code, cost caps, ...).
  4. Rebuild on demand: the version only moves when the rules changed.

Docs: docs/gateway/rule-snapshot.mdx · Dashboard: Platform › System Status
"""

from __future__ import annotations

import time

from _common import check, ensure_chat_route, expect, management, run, step


def main() -> None:
    s = management()

    step("1. Snapshot status")
    before = expect(s.post("/gateway/runtime/snapshot/rebuild"))
    print(
        f"  version {before['version']}, {before['size_bytes']} bytes, "
        f"{before['fallback_markers']} fallback markers, in Redis: {before['in_redis']}"
    )

    step("2. Change a rule, watch the version move")
    route = ensure_chat_route(per_user_rpm_limit=60)
    deadline = time.monotonic() + 5
    status = before
    while time.monotonic() < deadline:
        status = expect(s.get("/gateway/runtime/snapshot/status"))
        if status["version"] > before["version"]:
            break
        time.sleep(0.1)
    check(status["version"] > before["version"], "the route change was not republished")
    print(
        f"  route {route['alias']} -> version {status['version']} "
        f"(trigger {status['trigger']}, published in {status['publish_latency_ms']} ms)"
    )

    step("3. Read the snapshot")
    doc = expect(s.get("/gateway/runtime/snapshot"))
    body = doc["snapshot"]
    check(doc["signature_valid"], "snapshot signature did not verify")
    check(any(r["route_id"] == route["id"] for r in body["routes"]), "new route missing")
    print(f"  signed, {doc['size_bytes']} bytes, {doc['age_seconds']:.1f} s old")
    for section in ("api_keys", "ip_acl", "budgets", "routes", "agents", "tool_policies"):
        print(f"  {section:<14} {len(body[section])}")
    print(f"  guardrail rules {len(body['guardrails']['rules'])}")
    for marker in body["requires_python"]:
        if marker["scope"] != "request":
            print(f"  python fallback: {marker['scope']} {marker['ref']} {marker['reason']}")

    step("4. Rebuild without a change")
    again = expect(s.post("/gateway/runtime/snapshot/rebuild"))
    check(again["version"] == status["version"], "a rebuild without changes moved the version")
    print(f"  still version {again['version']}")


if __name__ == "__main__":
    run(main)
