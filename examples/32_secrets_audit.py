"""
32 · Write-only secrets, rotation and the tamper-evident audit log.

  1. Store a credential (a search provider's bearer token): the API returns it masked.
  2. Update other fields while sending the mask back — the stored value is kept.
  3. The secret inventory: age, last rotation, which encryption key protects it.
  4. Rotate the secret and read its own audit timeline.
  5. Verify the workspace's audit hash chain (every event links to the previous one),
     and export the log.
  6. The governance audit pack: model usage, policy enforcements, approvals, capture
     policies and budget alerts for a period, in one document for an auditor.

Docs: docs/governance/security-controls.mdx, docs/governance/audit-log.mdx
Dashboard: Audit Log (/audit), Audit Pack (/governance-pack), Governance › Security
"""

from __future__ import annotations

from _common import check, expect, management, on_exit, run, step, suffix

MASK = "••••••••"


def main() -> None:
    s = management()

    step("1. Store a search provider with a bearer token")
    tool = expect(
        s.post(
            "/search-tools",
            json={
                "name": f"web-search-{suffix()}",
                "tool_type": "web",
                "auth_type": "bearer",
                "auth_config": {"token": "sk-search-original", "header_name": "X-Key"},
            },
        )
    )
    on_exit("delete search tool", lambda: s.delete(f"/search-tools/{tool['id']}"))
    print(f"  auth_config as returned: {tool['auth_config']}")
    check(tool["auth_config"]["token"] == MASK, "the token must come back masked")

    step("2. Change the header name; send the mask to keep the token")
    expect(s.put(f"/search-tools/{tool['id']}", json={"auth_config": {"token": MASK, "header_name": "X-Api-Key"}}))
    print(f"  now: {expect(s.get(f'/search-tools/{tool['id']}'))['auth_config']}")

    step("3. Secret inventory")
    inventory = expect(s.get("/security/secrets"))
    print(f"  primary key: {inventory['primary_key_id']}  derived key in use: {inventory['using_derived_key']}")
    secret = next(x for x in inventory["items"] if x["owner_id"] == tool["id"])
    print(f"  {secret['label']}: {secret['age_days']}d ({secret['age_status']}), rotations={secret['rotation_count']}")

    step("4. Rotate it, then read its audit timeline")
    rotated = expect(s.post(f"/security/secrets/{secret['id']}/rotate", json={"values": {"token": "sk-search-rotated"}}))
    print(f"  rotations={rotated['rotation_count']}, last rotated by {rotated['rotated_by_label']}")
    timeline = expect(s.get("/audit/events", params={"target_type": "secret", "target_id": secret["id"]}))
    for event in reversed(timeline["items"]):
        print(f"  {event['created_at'][:19]} {event['action']:<15} by {event['actor_label']}")

    step("5. Verify the audit hash chain, export the log")
    verification = expect(s.get("/audit/verify"))
    print(f"  ok={verification['ok']} checked={verification['checked']} head={verification['head_hash'][:16]}…")
    check(verification["ok"], "the audit chain should verify")
    export = s.get("/audit/events/export", params={"format": "csv"})
    expect(export, 200)
    print(f"  export: {len(export.content)} bytes ({export.headers.get('content-type')})")

    step("6. Governance audit pack for an auditor")
    pack = expect(s.get("/governance/audit-pack"))
    print(f"  {pack['period_from'][:10]} .. {pack['period_to'][:10]}: {len(pack['policy_enforcements'])} policy enforcement(s), {len(pack['approvals'])} approval(s), {len(pack['data_capture_policies'])} capture polic(ies)")


if __name__ == "__main__":
    run(main)
