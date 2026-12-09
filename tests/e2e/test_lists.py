"""End-to-end verification of the list standard: server sort, search and paging
(review Wave 3.5 items 24 and 30).

Replays what the dashboard's tables send against a running API and asserts each step:

  1. Signs in as the platform admin.
  2. Sweep: every GET list in the OpenAPI spec that takes ``sort`` names its keys
     ("Sort key: a, b"); each key answers 200 in both directions with ``X-Total-Count``,
     an unknown key is 422 naming the allowed keys, and ``dir=sideways`` is 422.
  3. Real rows, real ordering: throwaway gateway routes, outcomes, tool policies and
     guardrail rules (inactive / draft / disabled, so no traffic is affected) are found
     by ``q`` with the right total, come back in the requested order both ways, page with
     ``limit``/``offset``, and a ``%`` in ``q`` is matched literally.
  4. Chargeback report rows take ``q``, ``exceptions_only`` and ``sort`` while the month's
     totals stay whole.
  5. API key inline rename: an over-long name is a 422 on ``name`` (the field the
     dashboard marks), and the key is unchanged.

Everything it creates is removed at the end (set RUNLEDGER_E2E_KEEP=1 to inspect it in the UI).

Usage:
    pytest tests/e2e/test_lists.py   (needs a running stack; see conftest.py)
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
            print(f"  ✗ {label} {str(detail)[:300]}")


def _items(resp: httpx.Response) -> list[dict[str, Any]]:
    body = resp.json()
    return body if isinstance(body, list) else body.get("items", [])


def run(args: argparse.Namespace) -> int:
    check = Check()
    http = httpx.Client(base_url=args.base_url.rstrip("/"), timeout=60)
    login = http.post("/auth/login", json={"email": args.email, "password": args.password})
    if login.status_code != 200:
        print(f"Sign-in failed ({login.status_code}): {login.text[:200]}")
        return 2
    http.headers["Authorization"] = f"Bearer {login.json()['api_key']}"

    def get(path: str, **params: Any) -> httpx.Response:
        return http.get(path, params=params)

    # ── 2. Sweep every sortable list ────────────────────────────────────────────
    print("\n→ every sortable list: each key both ways, unknown key and bad direction refused")
    spec = http.get("/openapi.json").json()
    sortable: dict[str, list[str]] = {}
    for path, ops in sorted(spec["paths"].items()):
        op = ops.get("get")
        if op is None or "{" in path:
            continue
        params = {p["name"]: p for p in op.get("parameters", []) if p.get("in") == "query"}
        if any(p.get("required") for p in params.values()):
            continue
        desc = (params.get("sort") or {}).get("description") or ""
        if desc.startswith("Sort key: "):
            # "Sort key: a, b" or "Sort key: a, b (default: newest first)".
            keys = desc[len("Sort key: ") :].split("(")[0]
            sortable[path] = [k.strip() for k in keys.split(",") if k.strip()]
    expected = {
        "/outcomes", "/evaluations/scores", "/gateway/routes", "/guardrails",
        "/guardrails/events", "/tool-policies", "/analytics/monitoring/security-events",
        "/analytics/monitoring/alerts", "/analytics/monitoring/gateway-requests", "/agents",
        "/approvals", "/audit/events", "/users/all", "/billing/chargeback-report",
        "/settings/api-keys",
    }  # fmt: skip
    missing = expected - set(sortable)
    check(not missing, f"{len(sortable)} lists publish their sort keys", sorted(missing))
    for path, keys in sortable.items():
        bad_keys = []
        for key in keys:
            for direction in ("asc", "desc"):
                r = get(path, sort=key, dir=direction, limit=5)
                if r.status_code != 200 or "x-total-count" not in r.headers:
                    bad_keys.append(f"{key}/{direction}→{r.status_code} {r.text[:120]}")
        check(not bad_keys, f"{path}: {len(keys)} keys sort both ways", bad_keys)
        unknown = get(path, sort="__nope__")
        check(
            unknown.status_code == 422 and keys[0] in unknown.text,
            f"{path}: unknown sort is 422 naming the keys",
            unknown.text[:200],
        )
        check(get(path, dir="sideways").status_code == 422, f"{path}: dir=sideways is 422")

    # ── 3. Real rows, real ordering ─────────────────────────────────────────────
    tag = f"e2e-lists-{uuid.uuid4().hex[:8]}"
    created: dict[str, list[str]] = {"routes": [], "outcomes": [], "policies": [], "rules": []}
    try:
        print("\n→ gateway routes: search, sort and paging on real rows")
        for name, prio in (("a", 30), ("b", 10), ("c", 20)):
            r = http.post(
                "/gateway/routes",
                json={
                    "alias": f"{tag}-{name}",
                    "provider": "ollama",
                    "target_model": f"model-{name}",
                    "priority": prio,
                },
            )
            check(r.status_code == 201, f"route {tag}-{name} created", r.text[:200])
            if r.status_code == 201:
                rid = r.json()["id"]
                created["routes"].append(rid)
                # Switch it off at once: the aliases are never called, but keep the gateway clean.
                off = http.put(f"/gateway/routes/{rid}", json={"is_active": False})
                check(off.status_code == 200, f"route {tag}-{name} deactivated", off.text[:200])
        base = {"q": tag, "include_inactive": "true"}
        r = get("/gateway/routes", **base, sort="alias", dir="desc")
        aliases = [i["alias"] for i in _items(r)]
        check(r.headers.get("x-total-count") == "3", "q finds exactly the 3 routes", r.headers)
        check(aliases == [f"{tag}-c", f"{tag}-b", f"{tag}-a"], "alias desc", aliases)
        r = get("/gateway/routes", **base, sort="priority", dir="asc")
        check([i["priority"] for i in _items(r)] == [10, 20, 30], "priority asc", _items(r))
        r = get("/gateway/routes", **base, sort="alias", dir="asc", limit=1, offset=1)
        check(
            [i["alias"] for i in _items(r)] == [f"{tag}-b"]
            and r.headers.get("x-has-more") == "true",
            "limit/offset page the sorted rows",
            _items(r),
        )
        r = get("/gateway/routes", include_inactive="true", q=tag.replace("-", "%", 1))
        check(r.headers.get("x-total-count") == "0", "% in q is literal, not a wildcard")

        print("\n→ outcomes: search and sort by value")
        for name, value in (("x", "5.00"), ("y", "20.00"), ("z", "1.00")):
            r = http.post(
                "/outcomes",
                json={"outcome_type": f"{tag}-{name}", "success": name != "z", "value_usd": value},
            )
            check(r.status_code == 201, f"outcome {tag}-{name} recorded", r.text[:200])
            if r.status_code == 201:
                created["outcomes"].append(r.json()["id"])
        r = get("/outcomes", q=tag, sort="value_usd", dir="desc")
        check(r.headers.get("x-total-count") == "3", "q finds the 3 outcomes", r.headers)
        types = [i["outcome_type"] for i in _items(r)]
        check(types == [f"{tag}-y", f"{tag}-x", f"{tag}-z"], "value_usd desc", types)
        r = get("/outcomes", q=tag, success="false")
        check([i["outcome_type"] for i in _items(r)] == [f"{tag}-z"], "q combines with filters")

        print("\n→ tool policies: search and sort")
        for name, prio in (("m", 500), ("n", 50)):
            r = http.post(
                "/tool-policies",
                json={
                    "name": f"{tag} {name}",
                    "tool_name": f"{tag}_{name}",
                    "action": "block",
                    "priority": prio,
                    "is_active": False,
                },
            )
            check(r.status_code == 201, f"policy {tag} {name} created (inactive)", r.text[:200])
            if r.status_code == 201:
                created["policies"].append(r.json()["id"])
        r = get("/tool-policies", q=tag, include_inactive="true", sort="priority", dir="asc")
        names = [i["name"] for i in _items(r)]
        check(names == [f"{tag} n", f"{tag} m"], "priority asc", names)
        check(r.headers.get("x-total-count") == "2", "X-Total-Count counts the matches")

        print("\n→ guardrail rules: search and sort")
        for name, sev in (("p", "low"), ("q", "high")):
            r = http.post(
                "/guardrails",
                json={"name": f"{tag} {name}", "status": "draft", "severity": sev},
            )
            check(r.status_code == 201, f"guardrail {tag} {name} created (draft)", r.text[:200])
            if r.status_code == 201:
                created["rules"].append(r.json()["id"])
        r = get("/guardrails", q=tag, sort="name", dir="desc")
        check([i["name"] for i in _items(r)] == [f"{tag} q", f"{tag} p"], "name desc", _items(r))
        check(r.headers.get("x-total-count") == "2", "X-Total-Count counts the matches")

        print("\n→ chargeback report rows: q, exceptions_only, sort; totals stay whole")
        whole = get("/billing/chargeback-report", dimension="feature_tag")
        check(whole.status_code == 200, "report loads", whole.text[:200])
        if whole.status_code == 200:
            report = _items(whole)[0]
            r = get("/billing/chargeback-report", dimension="feature_tag", q=tag)
            filtered = _items(r)[0]
            check(
                filtered["total_cost_usd"] == report["total_cost_usd"]
                and r.headers.get("x-total-count") == "0",
                "q filters rows, not the month's total",
                (filtered["total_cost_usd"], report["total_cost_usd"]),
            )
            r = get(
                "/billing/chargeback-report", dimension="feature_tag", sort="cost_usd", dir="asc"
            )
            costs = [float(b["cost_usd"]) for b in _items(r)[0]["breakdown"]]
            check(costs == sorted(costs), "cost_usd asc", costs[:10])
            r = get("/billing/chargeback-report", dimension="feature_tag", exceptions_only="true")
            rows = _items(r)[0]["breakdown"]
            check(
                all(
                    b["allocation_status"] != "allocated" or b["coverage_status"] != "budgeted"
                    for b in rows
                ),
                f"exceptions_only keeps only exceptions ({len(rows)} rows)",
            )

        print("\n→ API key inline rename: field error, key unchanged")
        key = http.post("/settings/api-keys", json={"name": f"{tag} key", "scopes": ["ingest"]})
        check(key.status_code == 201, "throwaway key created", key.text[:200])
        if key.status_code == 201:
            key_id = key.json()["id"]
            try:
                r = http.put(f"/settings/api-keys/{key_id}", json={"name": "x" * 256})
                locs = [d.get("loc") for d in r.json().get("detail", [])] if r.content else []
                check(
                    r.status_code == 422 and ["body", "name"] in locs,
                    "256-character name is 422 on body.name",
                    r.text[:200],
                )
                r = get("/settings/api-keys", q=f"{tag} key")
                check(
                    [i["name"] for i in _items(r)] == [f"{tag} key"],
                    "key keeps its name after the refused rename",
                    _items(r),
                )
                r = http.put(f"/settings/api-keys/{key_id}", json={"name": f"{tag} renamed"})
                check(r.status_code == 200, "a valid rename saves", r.text[:200])
            finally:
                if not args.keep:
                    http.delete(f"/settings/api-keys/{key_id}")
    finally:
        if not args.keep:
            print("\n→ cleanup")
            for rid in created["routes"]:
                check(
                    http.delete(f"/gateway/routes/{rid}").status_code in (200, 204), "route removed"
                )
            for oid in created["outcomes"]:
                check(http.delete(f"/outcomes/{oid}").status_code in (200, 204), "outcome removed")
            for pid in created["policies"]:
                check(
                    http.delete(f"/tool-policies/{pid}").status_code in (200, 204),
                    "policy archived",
                )
            for gid in created["rules"]:
                check(
                    http.delete(f"/guardrails/{gid}").status_code in (200, 204), "guardrail removed"
                )

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    for label in check.failures:
        print(f"  FAILED: {label}")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8201")
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    parser.add_argument("--keep", action="store_true", help="Keep what the run created.")
    return parser


@pytest.mark.live
def test_lists(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
