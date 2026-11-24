"""
Example 186 — First-run checklist and notification digest (W2-D)

Demonstrates:
  1. GET  /onboarding/checklist          the four first-run steps, computed from real
                                          records (works with a workspace API key)
  2. GET  /notifications                 alert firings + pending approvals for a user
  3. POST /notifications/read            mark them read after you have seen them

Use 1 as a CI or provisioning gate: `--require` exits non-zero until the workspace has
a provider route, a gateway request, a budget and a policy. The notification feed is
per user, so 2 and 3 sign in with a dashboard account (RUNLEDGER_EMAIL /
RUNLEDGER_PASSWORD); skip them by leaving those unset.

Run it
──────
    RUNLEDGER_API_KEY=rl_... python examples/186_first_run_checklist.py --require
    RUNLEDGER_EMAIL=admin@example.com RUNLEDGER_PASSWORD=... \
        python examples/186_first_run_checklist.py --digest --mark-read
"""

from __future__ import annotations

import argparse
import os
import sys

import httpx

BASE_URL = os.environ.get("RUNLEDGER_BASE_URL", "http://localhost:8201").rstrip("/")


def checklist(client: httpx.Client, key: str) -> bool:
    data = (
        client.get("/onboarding/checklist", headers={"Authorization": f"Bearer {key}"})
        .raise_for_status()
        .json()
    )
    print(f"First run: {data['completed']}/{data['total']} steps ({data['pct']}%)")
    if not data["workflow"]["defined"]:
        print(f"  (no workflow yet: start at {data['workflow']['wizard_href']} in the dashboard)")
    for step in data["steps"]:
        mark = "x" if step["done"] else " "
        print(f"  [{mark}] {step['title']}: {step['evidence']}")
        if not step["done"]:
            print(f"        do it at {step['href']}  |  docs/{step['docs_path']}")
    return data["completed"] == data["total"]


def digest(client: httpx.Client, email: str, password: str, mark_read: bool) -> None:
    login = client.post(
        "/auth/login", json={"email": email, "password": password}
    ).raise_for_status()
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}
    feed = (
        client.get("/notifications", headers=session, params={"unread_only": "true"})
        .raise_for_status()
        .json()
    )
    if not feed["sources"]:
        print("\nNotifications: your role sees neither alerts nor approvals.")
        return
    print(f"\nNotifications: {feed['unread']} unread ({', '.join(feed['sources'])})")
    for item in feed["items"]:
        print(f"  - {item['created_at'][:16]}  {item['title']}: {item['body']}")
    if mark_read and feed["items"]:
        r = (
            client.post("/notifications/read", headers=session, json={"all": True})
            .raise_for_status()
            .json()
        )
        print(f"  marked {r['marked']} read; {r['unread']} unread left")
    client.post("/auth/logout", headers=session)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--require", action="store_true", help="exit 1 unless every step is done")
    parser.add_argument("--digest", action="store_true", help="print unread notifications")
    parser.add_argument("--mark-read", action="store_true", help="mark the digest read")
    args = parser.parse_args()

    ok = True
    with httpx.Client(base_url=BASE_URL, timeout=30) as client:
        key = os.environ.get("RUNLEDGER_API_KEY")
        if key:
            ok = checklist(client, key)
        email, password = os.environ.get("RUNLEDGER_EMAIL"), os.environ.get("RUNLEDGER_PASSWORD")
        if args.digest and email and password:
            digest(client, email, password, args.mark_read)
    return 1 if args.require and not ok else 0


if __name__ == "__main__":
    sys.exit(main())
