"""End-to-end verification of first run and guidance (review W2-D).

Asserts against a running stack, as a workspace admin:

  1. GET /onboarding/checklist returns the four steps (connect provider, first
     gateway request, budget, policy) plus the workflow wizard link, and every
     ``done`` agrees with the records it counts.
  2. Steps follow real data: creating a gateway route, a budget and a tool policy
     makes their steps done; deleting them again puts each back where it was.
     Nothing in the API lets a step be ticked by hand.
  3. Notification centre: the admin's feed covers alert firings, approvals, guardrail
     alerts and budget breaches (the breach flow is in test_budgets.py); a new
     approval request shows up unread in
     GET /notifications and the unread count; marking it read (by id), marking it
     unread again, and "mark all read" all change the count; ids the user can't see
     are ignored; bad ids are 422; cancelling the approval drops it from the feed.
  4. The feed needs a dashboard session: a workload API key gets 401.
  5. With RUNLEDGER_E2E_WEB_URL: the vendored Redoc bundle is served from the dashboard origin
     and the CSP allows its blob: worker (the API Explorer at /api-docs).

Everything the script creates is removed at the end.

Usage:
    pytest tests/e2e/test_firstrun.py   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import sys
import uuid
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

STEP_KEYS = ["connect_provider", "first_request", "set_budget", "add_policy"]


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


def run(args: argparse.Namespace) -> int:
    check = Check()
    api = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=30)
    sfx = uuid.uuid4().hex[:8]

    def call(
        method: str, path: str, key: str | None = None, body: Any = None, **kw: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return api.request(method, path, headers=headers, json=body, **kw)

    login = call("POST", "/auth/login", body={"email": args.email, "password": args.password})
    if login.status_code != 200:
        print(f"Sign-in failed: {login.status_code} {login.text[:200]}")
        return 1
    admin = login.json()["api_key"]

    created: dict[str, list[str]] = {
        "routes": [],
        "budgets": [],
        "policies": [],
        "approvals": [],
        "keys": [],
    }

    def checklist() -> dict[str, Any]:
        r = call("GET", "/onboarding/checklist", admin)
        assert r.status_code == 200, r.text
        return r.json()

    def steps_of(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {s["key"]: s for s in data["steps"]}

    try:
        print("\n[1] Checklist shape")
        before = checklist()
        steps = steps_of(before)
        check([s["key"] for s in before["steps"]] == STEP_KEYS, "four steps in order", list(steps))
        check(before["total"] == 4, "total is 4", before["total"])
        check(
            before["completed"] == sum(1 for s in before["steps"] if s["done"]),
            "completed counts the done steps",
        )
        check(before["pct"] == round(before["completed"] * 100 / 4), "pct matches", before["pct"])
        check(
            all(s["done"] == (s["count"] > 0) for s in before["steps"]),
            "every step is done exactly when its records exist",
            {k: (s["done"], s["count"]) for k, s in steps.items()},
        )
        check(
            before["workflow"]["wizard_href"] == "/workflows/new", "links the W1-F workflow wizard"
        )
        check(
            steps["first_request"]["href"] == "/workflows/new",
            "first-request step hands off to the wizard",
        )
        check(all(s["docs_path"] for s in before["steps"]), "every step links a docs page")
        hand = call("POST", "/onboarding/checklist", admin, {"key": "set_budget", "done": True})
        check(
            hand.status_code == 405,
            "steps can't be ticked by hand (no write endpoint)",
            hand.status_code,
        )

        print("\n[2] Steps follow real data")
        route = call(
            "POST",
            "/gateway/routes",
            admin,
            {"alias": f"verify-firstrun-{sfx}", "provider": "ollama", "target_model": "llama3"},
        )
        check(route.status_code == 201, "gateway route created", route.text[:200])
        if route.status_code == 201:
            created["routes"].append(route.json()["id"])
        budget = call(
            "POST",
            "/budgets",
            admin,
            {
                "scope_type": "feature_tag",
                "scope_id": f"verify-firstrun-{sfx}",
                "period_type": "monthly",
                "limit_usd": 5,
                "action": "notify",
            },
        )
        check(budget.status_code == 201, "budget created", budget.text[:200])
        if budget.status_code == 201:
            created["budgets"].append(budget.json()["id"])
        policy = call(
            "POST",
            "/tool-policies",
            admin,
            {"name": f"verify-firstrun-{sfx}", "tool_name": f"vf_{sfx}_shell", "action": "block"},
        )
        check(policy.status_code == 201, "tool policy created", policy.text[:200])
        if policy.status_code == 201:
            created["policies"].append(policy.json()["id"])

        during = steps_of(checklist())
        for key, before_key in (
            ("connect_provider", "connect_provider"),
            ("set_budget", "set_budget"),
            ("add_policy", "add_policy"),
        ):
            check(during[key]["done"], f"{key} is done", during[key]["evidence"])
            check(
                during[key]["count"] == steps[before_key]["count"] + 1,
                f"{key} counts the new record",
                (steps[before_key]["count"], during[key]["count"]),
            )
        check(
            "ollama" in during["connect_provider"]["meta"].get("providers", []),
            "provider listed in evidence",
        )
        if not during["first_request"]["done"]:
            print(
                "    note: no gateway request recorded yet; send one through gateway-rs to complete step 2"
            )

        for rid in created["routes"]:
            check(
                call("DELETE", f"/gateway/routes/{rid}", admin).status_code == 204, "route deleted"
            )
        for bid in created["budgets"]:
            check(call("DELETE", f"/budgets/{bid}", admin).status_code == 204, "budget deleted")
        for pid in created["policies"]:
            check(
                call("DELETE", f"/tool-policies/{pid}", admin).status_code in (200, 204),
                "policy deleted",
            )
        created["routes"].clear()
        created["budgets"].clear()
        created["policies"].clear()
        after = steps_of(checklist())
        check(
            all(after[k]["done"] == steps[k]["done"] for k in STEP_KEYS),
            "deleting the records puts every step back where it was",
            {k: (steps[k]["done"], after[k]["done"]) for k in STEP_KEYS},
        )

        print("\n[3] Notification centre")
        feed = call("GET", "/notifications", admin)
        check(feed.status_code == 200, "GET /notifications", feed.text[:200])
        check(
            set(feed.json().get("sources", [])) == {"alert", "approval", "guardrail", "budget"},
            "admin sees alerts, approvals, guardrail alerts and budget breaches",
            feed.json().get("sources"),
        )
        # Every guardrail alert from the last 30 days is in the feed (W3.5-C).
        galerts = call("GET", "/guardrails/alerts", admin, params={"limit": 20})
        if galerts.status_code == 200 and galerts.json().get("items"):
            feed_ids = {
                i["id"]
                for i in call("GET", "/notifications", admin, params={"limit": 200}).json()["items"]
            }
            newest = galerts.json()["items"][0]["id"]
            check(f"guardrail:{newest}" in feed_ids, "newest guardrail alert is in the feed")
        base_unread = call("GET", "/notifications/unread-count", admin).json()["unread"]

        appr = call(
            "POST",
            "/approvals",
            admin,
            {
                "request_type": "tool_allow",
                "request": {"tool_name": f"vf_{sfx}_tool"},
                "reason": "verify-firstrun",
            },
        )
        check(appr.status_code == 201, "approval requested", appr.text[:200])
        appr_id = appr.json().get("id") if appr.status_code == 201 else None
        if appr_id and appr.json().get("status") == "pending":
            created["approvals"].append(appr_id)
            nid = f"approval:{appr_id}"
            items = {i["id"]: i for i in call("GET", "/notifications", admin).json()["items"]}
            check(nid in items and not items[nid]["read"], "new approval is in the feed, unread")
            check(
                items.get(nid, {}).get("href") == f"/approvals?id={appr_id}",
                "item links to the approval",
            )
            check(
                call("GET", "/notifications/unread-count", admin).json()["unread"]
                == base_unread + 1,
                "unread count +1",
            )

            hidden = f"approval:{uuid.uuid4()}"
            r = call("POST", "/notifications/read", admin, {"ids": [nid, hidden]})
            check(
                r.status_code == 200 and r.json()["ignored"] == [hidden],
                "unknown ids are ignored",
                r.text[:200],
            )
            check(r.json().get("unread") == base_unread, "marking read lowers the count", r.json())
            unread_only = call(
                "GET", "/notifications", admin, params={"unread_only": "true"}
            ).json()
            check(
                nid not in {i["id"] for i in unread_only["items"]},
                "read item leaves the unread-only view",
            )

            check(
                call("DELETE", f"/notifications/{nid}/read", admin).status_code == 204,
                "mark unread again",
            )
            check(
                call("GET", "/notifications/unread-count", admin).json()["unread"]
                == base_unread + 1,
                "count is back",
            )

            r = call("POST", "/notifications/read", admin, {"all": True})
            check(
                r.status_code == 200 and r.json()["unread"] == 0,
                "mark all read clears the count",
                r.text[:200],
            )

            check(
                call("POST", "/notifications/read", admin, {"ids": ["breach:123"]}).status_code
                == 422,
                "bad id is 422",
            )
            check(
                call("POST", "/notifications/read", admin, {}).status_code == 422,
                "empty body is 422",
            )

            cancel = call("DELETE", f"/approvals/{appr_id}", admin)
            check(cancel.status_code == 200, "approval cancelled", cancel.text[:200])
            created["approvals"].clear()
            ids = {i["id"] for i in call("GET", "/notifications", admin).json()["items"]}
            check(nid not in ids, "a decided approval leaves the feed")
        elif appr_id:
            print(f"    note: approval was auto-{appr.json().get('status')}; skipping feed checks")

        print("\n[4] Session only")
        key_resp = call("POST", "/settings/api-keys", admin, {"name": f"verify-firstrun-{sfx}"})
        if key_resp.status_code in (200, 201):
            data = key_resp.json()
            created["keys"].append(data.get("id") or data.get("key_id"))
            raw = data.get("api_key") or data.get("key")
            r = call("GET", "/notifications", raw)
            check(
                r.status_code == 401, "workload key can't read the notification feed", r.status_code
            )
            r = call("GET", "/onboarding/checklist", raw)
            check(r.status_code == 200, "workload key can read the checklist", r.status_code)
        else:
            check(False, "workload key created", key_resp.text[:200])

        if args.web_url:
            print("\n[5] API Explorer assets on the dashboard")
            web = httpx.Client(
                base_url=args.web_url.rstrip("/"), timeout=30, follow_redirects=False
            )
            js = web.get("/vendor/redoc.standalone.js")
            check(
                js.status_code == 200 and "javascript" in js.headers.get("content-type", ""),
                "Redoc bundle served from the dashboard origin",
                js.status_code,
            )
            csp = web.get("/login").headers.get("content-security-policy", "")
            check("worker-src 'self' blob:" in csp, "CSP allows Redoc's blob: worker", csp[:200])
            check(
                "script-src 'self'" in csp and "cdn.jsdelivr" not in csp,
                "CSP still has no third-party script hosts",
            )
    finally:
        for rid in created["routes"]:
            call("DELETE", f"/gateway/routes/{rid}", admin)
        for bid in created["budgets"]:
            call("DELETE", f"/budgets/{bid}", admin)
        for pid in created["policies"]:
            call("DELETE", f"/tool-policies/{pid}", admin)
        for aid in created["approvals"]:
            call("DELETE", f"/approvals/{aid}", admin)
        for kid in created["keys"]:
            if kid:
                call("DELETE", f"/settings/api-keys/{kid}", admin)

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    for f in check.failures:
        print(f"  - {f}")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8201")
    parser.add_argument("--web-url", default="")
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    return parser


@pytest.mark.live
def test_firstrun(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"
