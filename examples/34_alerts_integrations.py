"""
34 · Alerts, integrations, plugins and data retention.

  1. Alert rules on workspace metrics (error_rate, p95_latency, avg_score,
     spend_velocity): create, edit, search and sort the list, pause and re-enable several
     at once (bulk, the Undo the page offers), and read the alert history. A rule can
     notify a channel (Slack / webhook) and/or email.
  2. Slack: send a test message to an incoming webhook (set SLACK_WEBHOOK_URL; skipped
     otherwise).
  3. Kafka export: a destination for the event stream (bootstrap servers, topic prefix,
     redaction, event types). Set RUNLEDGER_KAFKA_BOOTSTRAP to a broker to add one and
     send a test event; docs/integrations/kafka-export.mdx shows a local consumer.
  4. Plugins: a webhook plugin on the governance hooks — create, edit, deactivate, delete.
  5. Retention: a policy that deletes payloads older than 30 days, and a dry-run purge
     that says how many rows a policy would touch before you run it for real.

Docs: docs/governance/alerts.mdx, docs/governance/notification-centre.mdx,
      docs/observability/onboarding.mdx, docs/governance/retention.mdx,
      docs/integrations/kafka-export.mdx · Dashboard: Governance › Alert Rules, Admin › Onboarding (connections)
"""

from __future__ import annotations

import os

from _common import check, expect, management, on_exit, run, step, suffix


def main() -> None:
    s = management()
    n = suffix()

    step("1. Alert rules")
    rules = [
        {"name": f"Error rate above 5% ({n})", "metric": "error_rate", "operator": "gt", "threshold": 0.05, "window_minutes": 15},
        {"name": f"p95 latency above 4 s ({n})", "metric": "p95_latency", "operator": "gt", "threshold": 4000, "window_minutes": 15},
        {"name": f"Spend velocity above $50/h ({n})", "metric": "spend_velocity", "operator": "gt", "threshold": 50, "window_minutes": 60},
    ]
    created = []
    for body in rules:
        rule = expect(s.post("/alerts/rules", json=body))
        on_exit(f"delete rule {rule['name']}", lambda rid=rule["id"]: s.delete(f"/alerts/rules/{rid}"))
        created.append(rule)
        print(f"  {rule['name']}: {rule['metric']} {rule['operator']} {rule['threshold']} over {rule['window_minutes']} min")
    expect(s.put(f"/alerts/rules/{created[0]['id']}", json={"threshold": 0.1, "email_enabled": True}))
    listed = expect(s.get("/alerts/rules", params={"q": n, "sort": "name", "dir": "asc", "status": "all"}))
    items = listed["items"]
    check([r["name"] for r in items] == sorted(r["name"] for r in created), "search + sort should return our three rules by name")
    ids = [r["id"] for r in created]
    paused = expect(s.post("/alerts/rules/bulk", json={"ids": ids, "action": "disable"}))
    still_active = expect(s.get("/alerts/rules", params={"q": n, "status": "active"}))["items"]
    check(sorted(paused["updated"]) == sorted(ids) and not still_active, "bulk disable should pause all three")
    expect(s.post("/alerts/rules/bulk", json={"ids": ids, "action": "enable"}))  # the page's Undo
    print(f"  {len(items)} rule(s); paused and re-enabled in bulk; history: {len(expect(s.get('/alerts/history', params={'limit': 10}))['items'])} recent alert(s)")

    step("2. Slack test message")
    webhook = os.getenv("SLACK_WEBHOOK_URL", "")
    if webhook:
        result = expect(s.post("/integrations/slack/test", json={"webhook_url": webhook}))
        print(f"  Slack: ok={result['ok']} {result.get('error') or ''}")
    else:
        print("  skipped: set SLACK_WEBHOOK_URL to send a test message")

    step("3. Kafka export destination")
    configs = expect(s.get("/integrations/kafka/configs"))
    print(f"  {len(configs.get('items', configs))} Kafka destination(s) configured")
    bootstrap = os.getenv("RUNLEDGER_KAFKA_BOOTSTRAP", "")
    if not bootstrap:
        print("  set RUNLEDGER_KAFKA_BOOTSTRAP (a broker the API can resolve) to add one")
    else:
        kafka = expect(
            s.post(
                "/integrations/kafka/configs",
                json={
                    "label": f"analytics-{n}",
                    "bootstrap_servers": bootstrap,
                    "topic_prefix": "runledger",
                    "redaction_mode": "metadata_only",
                    "event_types": ["run.completed", "run.failed", "budget.breached"],
                },
            )
        )
        on_exit("delete kafka config", lambda: s.delete(f"/integrations/kafka/configs/{kafka['id']}"))
        test = s.post(f"/integrations/kafka/configs/{kafka['id']}/test")
        print(f"  {kafka['label']} -> {kafka['bootstrap_servers']}: test {test.status_code} {test.text[:120]}")

    step("4. A webhook plugin")
    plugin = expect(
        s.post(
            "/plugins",
            json={
                "name": f"ticket-sync-{n}",
                "description": "Opens a ticket when a tool call is blocked or held",
                "plugin_type": "webhook",
                "hooks": ["on_guardrail_violation", "on_approval_required"],
                "config": {"url": "https://hooks.example.internal/runledger"},
            },
        )
    )
    on_exit("delete plugin", lambda: s.delete(f"/plugins/{plugin['id']}"))
    expect(s.put(f"/plugins/{plugin['id']}", json={"is_active": False, "priority": 5}))
    got = expect(s.get(f"/plugins/{plugin['id']}"))
    print(f"  {got['name']} ({got['plugin_type']}) hooks={got['hooks']} active={got['is_active']}")
    check(not got["is_active"], "the plugin should be deactivated")

    step("5. Retention: a policy and a dry-run purge")
    policy = expect(
        s.post(
            "/retention/policies",
            json={"resource_type": "payloads", "action": "delete", "scope": "workspace", "max_age_days": 30},
        )
    )
    on_exit("delete retention policy", lambda: s.delete(f"/retention/policies/{policy['id']}"))
    preview = expect(s.post("/retention/purge", json={"policy_id": policy["id"], "dry_run": True}))
    print(f"  payloads older than 30 days: {preview['affected_rows']} row(s) would be deleted (cutoff {preview['cutoff']})")
    check(preview["dry_run"], "the purge must be a dry run")
    user_purge = expect(
        s.post(
            "/retention/purge",
            json={"resource_type": "payloads", "action": "scrub", "scope": "end_user", "scope_value": "user-42", "dry_run": True},
        )
    )
    print(f"  scrub everything for end user user-42 (right to erasure): {user_purge['affected_rows']} row(s)")


if __name__ == "__main__":
    run(main)
