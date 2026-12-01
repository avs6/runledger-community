"""
53 · Platform health: is RunLedger itself healthy?

  1. Probes for load balancers and orchestrators (no auth): /health/live (process up),
     /health/ready (database, Redis and migrations reachable), /health (overall, 503 when
     degraded). The gateway has its own /health/live and /health/ready.
  2. System status (Admin › System status): per-component health, queue depth, worker
     heartbeats and version skew across api / workers / beat.
  3. Backups: the backup configuration, status and recent history (running a backup or a
     restore drill is POST /settings/backups/run and /restore-drill).
  4. Email delivery status (SMTP configured or not; reports and alerts use it).

Docs: docs/administration/system-status.mdx, docs/backup-restore.md,
      docs/administration/email-delivery.md · Dashboard: Admin › System Status
"""

from __future__ import annotations

import httpx
from _common import BASE_URL, GATEWAY_URL, check, expect, management, run, step


def main() -> None:
    step("1. Probes (no auth)")
    for base, path in [(BASE_URL, "/health/live"), (BASE_URL, "/health/ready"), (GATEWAY_URL, "/health/ready")]:
        r = httpx.get(f"{base}{path}", timeout=10)
        print(f"  {base}{path} -> {r.status_code} {r.text[:100]}")
        check(r.status_code == 200, f"{path} is not healthy")
    overall = httpx.get(f"{BASE_URL}/health", timeout=10)
    print(f"  {BASE_URL}/health -> {overall.status_code} {overall.json()}")

    s = management()
    step("2. System status")
    status = expect(s.get("/system/status"))
    print(f"  healthy={status['healthy']} environment={status['environment']} uptime={status['uptime_seconds']:.0f}s")
    for comp in status["versions"]["components"]:
        print(f"  {comp['component']:<8} {comp['version']} ({comp['build_sha']}) {comp['status']}")
    print(f"  version skew: {status['versions']['skew']}; beat: {status['beat']['status']}; migrations: {status['migrations']['status']}")
    for q in status["queues"]:
        print(f"  queue {q['queue']:<12} depth {q['depth']:<4} {q['status']}")

    step("3. Backups")
    config = expect(s.get("/settings/backups/config"))
    backup_status = expect(s.get("/settings/backups/status"))
    print(f"  configured: {bool(config)}; status: {backup_status['message']}")

    step("4. Email delivery")
    email = expect(s.get("/settings/email/status"))
    print(f"  {', '.join(f'{k}={v}' for k, v in list(email.items())[:4])}")


if __name__ == "__main__":
    run(main)
