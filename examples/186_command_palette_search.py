"""
Example 186 — Find a workflow fast, then keep the view (search + preferences APIs)

What the dashboard's ⌘K palette and "Views" menu do, from a script:
  1. GET /search                — runs, workflows, keys and routes matching a term,
                                  in the current workspace only, paged
  2. POST /preferences          — save the matching runs filter as a named view
                                  (and pin it as a chip on the Runs page)
  3. PUT /preferences/settings  — switch to absolute times and compact density
  4. POST /workflows/bulk       — archive the matching workflows, then undo (restore)

Search works with a workload key (`read` scope; API keys are only searched for admins).
Preferences belong to a dashboard user, so this example signs in with email/password.

Run it
──────
    pip install httpx python-dotenv
    RUNLEDGER_EMAIL=admin@runledger.local RUNLEDGER_PASSWORD=runledger \
        python examples/186_command_palette_search.py --term support
    # add --archive-demo to archive and immediately restore the matching workflows
"""

from __future__ import annotations

import argparse
import os
import sys

import httpx
from dotenv import load_dotenv

load_dotenv()
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_URL = os.getenv("RUNLEDGER_BASE_URL", "http://localhost:8201").rstrip("/")


def main() -> int:
    parser = argparse.ArgumentParser(description="Search, save a view, bulk archive + undo")
    parser.add_argument("--term", default="support", help="text to search for")
    parser.add_argument("--archive-demo", action="store_true", help="archive then restore hits")
    args = parser.parse_args()

    http = httpx.Client(base_url=BASE_URL, timeout=30)
    login = http.post(
        "/auth/login",
        json={
            "email": os.getenv("RUNLEDGER_EMAIL", "admin@runledger.local"),
            "password": os.getenv("RUNLEDGER_PASSWORD", "runledger"),
        },
    )
    if login.status_code != 200:
        print(f"Sign-in failed: {login.status_code} {login.text}")
        return 1
    http.headers["Authorization"] = f"Bearer {login.json()['api_key']}"

    # 1. Search, two hits per page.
    print(f"Searching for {args.term!r}")
    offset, workflow_ids = 0, []
    while True:
        page = http.get("/search", params={"q": args.term, "limit": 2, "offset": offset}).json()
        if offset == 0:
            print(f"  {page['total']} hits {page['counts']}")
        for hit in page["items"]:
            print(
                f"  [{hit['type']:8}] {hit['title']:<40} {hit['subtitle'] or ''}  -> {hit['href']}"
            )
            if hit["type"] == "workflow":
                workflow_ids.append(hit["id"])
        offset += 2
        if offset >= page["total"] or offset >= 20:
            break

    # 2. Save "failed runs for this term" as a view and pin it.
    query = f"search={args.term}&status=failed"
    for kind, name in (("saved_view", f"Failed: {args.term}"), ("pinned_filter", args.term)):
        r = http.post(
            "/preferences",
            json={"kind": kind, "scope": "runs", "name": name, "value": {"query": query}},
        )
        r.raise_for_status()
        print(f"{'Created' if r.status_code == 201 else 'Updated'} {kind} {name!r} -> /runs?{query}")

    # 3. Display settings follow the user to every browser.
    settings = http.put(
        "/preferences/settings", json={"time_format": "absolute", "density": "compact"}
    ).json()
    print(f"Settings now {settings}")

    # 4. Bulk archive is reversible: undo is the restore call.
    if args.archive_demo and workflow_ids:
        done = http.post("/workflows/bulk", json={"ids": workflow_ids, "action": "archive"}).json()
        print(f"Archived {len(done['updated'])}, failed {done['failed']}")
        undo = http.post("/workflows/bulk", json={"ids": done["updated"], "action": "restore"})
        print(f"Undo: restored {len(undo.json()['updated'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
