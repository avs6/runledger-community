"""End-to-end verification of the power-user layer (review W2-C) against a running API.

Replays what the ⌘K palette, saved views, display toggles and bulk actions do:

  1. Signs in and mints a workload key whose name carries a unique marker.
  2. Creates two workflows, a gateway route and one ingested run, all carrying the marker.
  3. Search: GET /search finds the run, both workflows, the key and the route; paging with
     limit/offset walks every hit once; types= filters; unknown types are a 422; a
     workload key searches too but never sees API keys (skipped_types).
  4. Isolation: a key in a second, new workspace finds none of it.
  5. Preferences: saved view upsert + rename + delete, pinned filter, settings
     (density, time format) with validation, recent items capped and cleared, and
     preferences refused to workload keys.
  6. Bulk: archive both workflows, undo (restore), with per-item results. Alert rules
     (Wave 3.5 #18): disable + enable (the Undo) and delete, per-item results, another
     workspace's rule fails alone; the list's q/status/sort filters. API keys: search by
     name, bulk revoke (the revoked key stops working), unknown ids fail per item.

Everything created is removed at the end (set RUNLEDGER_E2E_KEEP=1 to inspect it in the UI).
Needs the API, Redis and the Celery pipeline worker running (the run is ingested).

Usage:
    pytest tests/e2e/test_power_user.py   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def __call__(self, ok: bool, label: str, detail: Any = "") -> None:
        if ok:
            self.passed += 1
            print(f"  ✓ {label}")
        else:
            self.failures.append(label)
            print(f"  ✗ {label} {detail}")


class Api:
    def __init__(self, base_url: str) -> None:
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=30)

    def call(
        self,
        method: str,
        path: str,
        key: str | None = None,
        body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return self.http.request(method, path, headers=headers, json=body, params=params)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _run_events(feature: str) -> tuple[str, list[dict[str, Any]]]:
    run_id = str(uuid.uuid4())
    now = _iso(datetime.now(UTC))
    return run_id, [
        {"event_type": "run_start", "run_id": run_id, "started_at": now, "feature_tag": feature},
        {"event_type": "run_end", "run_id": run_id, "status": "succeeded", "ended_at": now},
    ]


def run(args: argparse.Namespace) -> int:  # noqa: PLR0915
    api = Api(args.base_url)
    check = Check()
    marker = f"vpower{uuid.uuid4().hex[:8]}"

    login = api.call("POST", "/auth/login", body={"email": args.email, "password": args.password})
    if login.status_code != 200:
        print(f"Sign-in failed ({login.status_code}): {login.text}")
        return 2
    sk = login.json()["api_key"]

    created: dict[str, list[str]] = {"keys": [], "workflows": [], "routes": [], "prefs": []}
    other_ws: str | None = None

    def _mint(name: str, workspace_id: str | None = None) -> str:
        body: dict[str, Any] = {"name": name, "scopes": ["read", "ingest"]}
        if workspace_id:
            body["workspace_id"] = workspace_id
        resp = api.call("POST", "/settings/api-keys", sk, body)
        resp.raise_for_status()
        created["keys"].append(resp.json()["id"])
        return str(resp.json()["key"])

    try:
        print("\n→ seeding a workflow, a route, a key and a run that share a marker")
        key = _mint(f"{marker} key")
        for i in (1, 2):
            wf = api.call(
                "POST",
                "/workflows",
                sk,
                {"name": f"{marker} flow {i}", "feature_tag": f"{marker}-{i}"},
            )
            check(wf.status_code == 201, f"workflow {i} created", wf.text)
            created["workflows"].append(wf.json()["id"])
        route = api.call(
            "POST",
            "/gateway/routes",
            sk,
            {"alias": f"{marker}-route", "provider": "ollama", "target_model": "llama3"},
        )
        check(route.status_code == 201, "route created", route.text)
        if route.status_code == 201:
            created["routes"].append(route.json()["id"])
        run_id, events = _run_events(f"{marker}-1")
        sent = api.call("POST", "/ingest/v1/batch", key, {"events": events})
        check(sent.status_code == 202, "run accepted", sent.text)

        print("\n→ global search")
        deadline = time.monotonic() + args.timeout
        body: dict[str, Any] = {}
        while time.monotonic() < deadline:
            body = api.call("GET", "/search", sk, params={"q": marker}).json()
            if body.get("counts", {}).get("run"):
                break
            time.sleep(1)
        counts = body.get("counts", {})
        check(counts.get("run") == 1, "search finds the ingested run", counts)
        check(counts.get("workflow") == 2, "search finds both workflows", counts)
        check(counts.get("api_key") == 1, "search finds the key (admin session)", counts)
        check(counts.get("route") == 1, "search finds the route", counts)
        check(body.get("total") == 5, "total is the sum of the counts", body.get("total"))
        run_hit = next((h for h in body.get("items", []) if h["type"] == "run"), {})
        check(run_hit.get("href") == f"/runs/{run_id}", "run hit links to the run page", run_hit)
        check(
            all("key_hash" not in h and "secret" not in str(h) for h in body.get("items", [])),
            "no key material in hits",
        )

        walked: list[str] = []
        for offset in range(6):
            page = api.call(
                "GET", "/search", sk, params={"q": marker, "limit": 1, "offset": offset}
            )
            walked += [f"{h['type']}:{h['id']}" for h in page.json()["items"]]
        check(
            len(walked) == 5 and len(set(walked)) == 5, "limit/offset walks every hit once", walked
        )
        only = api.call("GET", "/search", sk, params={"q": marker, "types": "workflow"}).json()
        check(set(only["counts"]) == {"workflow"} and len(only["items"]) == 2, "types= filters")
        bad = api.call("GET", "/search", sk, params={"q": marker, "types": "budget"})
        check(bad.status_code == 422, "unknown type is a 422", bad.status_code)
        wl = api.call("GET", "/search", key, params={"q": marker}).json()
        check(
            wl.get("skipped_types") == ["api_key"] and "api_key" not in wl.get("counts", {}),
            "workload key searches but never sees API keys",
            wl,
        )

        print("\n→ workspace isolation")
        ws = api.call("POST", "/org/workspaces", sk, {"name": f"{marker} other"})
        check(ws.status_code == 201, "second workspace created", ws.text)
        if ws.status_code == 201:
            other_ws = ws.json()["id"]
            other_key = _mint(f"{marker} other key", other_ws)
            foreign = api.call("GET", "/search", other_key, params={"q": marker}).json()
            check(
                foreign.get("total") == 0 and foreign.get("items") == [],
                "another workspace finds nothing",
                foreign,
            )

        print("\n→ preferences")
        view = {
            "kind": "saved_view",
            "scope": "runs",
            "name": f"{marker} failed",
            "value": {"query": "status=failed"},
        }
        made = api.call("POST", "/preferences", sk, view)
        check(made.status_code == 201, "saved view created", made.text)
        view_id = made.json().get("id")
        created["prefs"].append(view_id)
        again = api.call("POST", "/preferences", sk, {**view, "value": {"query": "status=error"}})
        check(
            again.status_code == 200 and again.json()["id"] == view_id,
            "same name upserts the view",
            again.text,
        )
        renamed = api.call("PATCH", f"/preferences/{view_id}", sk, {"name": f"{marker} errors"})
        check(renamed.status_code == 200, "saved view renamed", renamed.text)
        pin = api.call(
            "POST",
            "/preferences",
            sk,
            {**view, "kind": "pinned_filter", "name": f"{marker} pin"},
        )
        check(pin.status_code == 201, "filter pinned", pin.text)
        created["prefs"].append(pin.json().get("id"))
        pins = api.call(
            "GET", "/preferences", sk, params={"kind": "pinned_filter", "scope": "runs"}
        ).json()
        check(any(p["name"] == f"{marker} pin" for p in pins["items"]), "pins listed by page")
        bad_page = api.call("POST", "/preferences", sk, {**view, "scope": "billing"})
        check(bad_page.status_code == 422, "unknown page is a 422", bad_page.status_code)
        bad_href = api.call(
            "POST",
            "/preferences",
            sk,
            {
                "kind": "recent_item",
                "scope": "run",
                "name": "x",
                "value": {"label": "x", "href": "https://example.test"},
            },
        )
        check(bad_href.status_code == 422, "recent items only link inside the app")

        before = api.call("GET", "/preferences/settings", sk).json()
        settings = api.call(
            "PUT", "/preferences/settings", sk, {"density": "compact", "time_format": "absolute"}
        )
        check(
            settings.json() == {"density": "compact", "time_format": "absolute"},
            "settings saved",
            settings.text,
        )
        check(
            api.call("PUT", "/preferences/settings", sk, {"density": "huge"}).status_code == 422,
            "unknown density is a 422",
        )
        api.call("PUT", "/preferences/settings", sk, before)

        for i in range(22):
            api.call(
                "POST",
                "/preferences",
                sk,
                {
                    "kind": "recent_item",
                    "scope": "workflow",
                    "name": f"{marker}-{i}",
                    "value": {"label": f"Recent {i}", "href": f"/workflows?{i}"},
                },
            )
        recents = api.call("GET", "/preferences", sk, params={"kind": "recent_item"}).json()
        check(recents["total"] == 20, "recent items are capped at 20", recents["total"])
        check(
            recents["items"][0]["name"] == f"{marker}-21",
            "newest recent first",
            recents["items"][0],
        )
        cleared = api.call("DELETE", "/preferences", sk, params={"kind": "recent_item"})
        check(cleared.status_code == 204, "recent items cleared")
        refused = api.call("GET", "/preferences", key)
        check(refused.status_code in (401, 403), "workload keys have no preferences")

        print("\n→ bulk archive and undo")
        ids = created["workflows"]
        arch = api.call("POST", "/workflows/bulk", sk, {"ids": ids, "action": "archive"}).json()
        check(sorted(arch.get("updated", [])) == sorted(ids), "both workflows archived", arch)
        undo = api.call("POST", "/workflows/bulk", sk, {"ids": ids, "action": "restore"}).json()
        check(
            sorted(undo.get("updated", [])) == sorted(ids) and not undo.get("failed"),
            "undo restores both",
            undo,
        )
        missing = str(uuid.uuid4())
        mixed = api.call(
            "POST", "/workflows/bulk", sk, {"ids": [ids[0], missing], "action": "archive"}
        ).json()
        check(
            mixed.get("updated") == [ids[0]] and mixed["failed"][0]["id"] == missing,
            "per-item result for an unknown id",
            mixed,
        )

        print("\n→ bulk alert rules and API keys (Wave 3.5 #18)")
        rule_ids: list[str] = []
        for i in (1, 2):
            rule = api.call(
                "POST",
                "/alerts/rules",
                sk,
                {
                    "name": f"{marker} rule {i}",
                    "metric": "error_rate",
                    "operator": "gt",
                    "threshold": 0.5,
                },
            )
            check(rule.status_code == 201, f"alert rule {i} created", rule.text)
            rule_ids.append(rule.json()["id"])
        created["rules"] = rule_ids
        listed = api.call(
            "GET", "/alerts/rules", sk, params={"q": marker, "sort": "name", "dir": "desc"}
        )
        check(
            [r["id"] for r in listed.json().get("items", [])] == rule_ids[::-1]
            and listed.headers.get("x-total-count") == "2",
            "alert rules: q + sort on the server",
            listed.text[:200],
        )
        off = api.call(
            "POST", "/alerts/rules/bulk", sk, {"ids": rule_ids, "action": "disable"}
        ).json()
        paused = api.call(
            "GET", "/alerts/rules", sk, params={"q": marker, "status": "inactive"}
        ).json()
        check(
            sorted(off.get("updated", [])) == sorted(rule_ids) and len(paused["items"]) == 2,
            "bulk disable pauses both",
            off,
        )
        on = api.call(
            "POST", "/alerts/rules/bulk", sk, {"ids": rule_ids, "action": "enable"}
        ).json()
        active = api.call(
            "GET", "/alerts/rules", sk, params={"q": marker, "status": "active"}
        ).json()
        check(
            sorted(on.get("updated", [])) == sorted(rule_ids) and len(active["items"]) == 2,
            "enable undoes it",
            on,
        )
        ghost = str(uuid.uuid4())
        deleted = api.call(
            "POST", "/alerts/rules/bulk", sk, {"ids": [rule_ids[0], ghost], "action": "delete"}
        ).json()
        check(
            deleted.get("updated") == [rule_ids[0]] and deleted["failed"][0]["id"] == ghost,
            "bulk delete: per-item result for an unknown id",
            deleted,
        )
        bad_action = api.call(
            "POST", "/alerts/rules/bulk", sk, {"ids": rule_ids, "action": "archive"}
        )
        check(bad_action.status_code == 422, "unknown bulk action is a 422")

        spare_ids: list[str] = []
        spare_keys: list[str] = []
        for i in (1, 2):
            resp = api.call(
                "POST",
                "/settings/api-keys",
                sk,
                {"name": f"{marker} spare {i}", "scopes": ["read", "ingest"]},
            )
            resp.raise_for_status()
            created["keys"].append(resp.json()["id"])
            spare_ids.append(resp.json()["id"])
            spare_keys.append(resp.json()["key"])
        found = api.call(
            "GET",
            "/settings/api-keys",
            sk,
            params={"q": f"{marker} spare", "sort": "name", "dir": "asc"},
        )
        check(
            [k["id"] for k in found.json()] == spare_ids
            and found.headers.get("x-total-count") == "2",
            "API keys: q + sort on the server",
            found.text[:200],
        )
        revoked = api.call(
            "POST", "/settings/api-keys/bulk", sk, {"ids": [*spare_ids, ghost]}
        ).json()
        check(
            sorted(revoked.get("updated", [])) == sorted(spare_ids)
            and [f["id"] for f in revoked.get("failed", [])] == [ghost],
            "bulk revoke: both revoked, the unknown id fails alone",
            revoked,
        )
        dead = api.call("GET", "/runs", spare_keys[0], params={"limit": 1})
        check(dead.status_code == 401, "a bulk-revoked key stops working", dead.status_code)
        gone = api.call("GET", "/settings/api-keys", sk, params={"q": f"{marker} spare"}).json()
        check(gone == [], "revoked keys leave the list")
    finally:
        if not args.keep:
            for pid in created["prefs"]:
                if pid:
                    api.call("DELETE", f"/preferences/{pid}", sk)
            if created["workflows"]:
                api.call(
                    "POST",
                    "/workflows/bulk",
                    sk,
                    {"ids": created["workflows"], "action": "archive"},
                )
            for rule_id in created.get("rules", []):
                api.call("DELETE", f"/alerts/rules/{rule_id}", sk)
            for rid in created["routes"]:
                api.call("DELETE", f"/gateway/routes/{rid}", sk)
            for key_id in created["keys"]:
                api.call("DELETE", f"/settings/api-keys/{key_id}", sk)
            if other_ws:
                api.call("DELETE", f"/org/workspaces/{other_ws}", sk)

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    for label in check.failures:
        print(f"  FAILED: {label}")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8201")
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    parser.add_argument("--keep", action="store_true", help="Keep what the run created.")
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="Seconds to wait for the pipeline worker."
    )
    return parser


@pytest.mark.live
def test_power_user(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"
