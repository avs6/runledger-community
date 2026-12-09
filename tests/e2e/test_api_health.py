"""Call every read endpoint the dashboard can load and assert none fails with a 5xx.

Signs in as the platform admin, reads the OpenAPI spec, and sends GET to every path
that has no path parameters and no required query parameters (analytics views,
settings, lists), plus the related-context drawer (GET /context) for each entity type
that needs no id. Any 5xx or dropped connection is a failure. Catches stale column names, missing tables and response-schema mismatches,
which only surface when the endpoint is actually called.

Event-stream endpoints (paths ending in /stream) are opened, checked for status and the
first event, and closed, so the sweep doesn't wait out their maximum duration.

Each request uses a fresh connection: after a 500 the server closes the connection,
and reusing it would turn the next request into a spurious failure.

Usage:
    pytest tests/e2e/test_api_health.py   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import sys

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Never exercised here: side effects, streaming, or separate auth.
# List endpoints on the pagination standard (core/pagination.py).
PAGED = [
    "/settings/email/log",
    "/settings/email/history",
    "/settings/api-keys",
    "/tools/security-events",
    "/users",
    "/users/all",
    "/org/members",
    "/prompts",
    "/gateway/routes",
    "/billing/chargeback-report",
    "/analytics/annotations",
    "/analytics/regressions",
    "/alerts/rules",
    "/budgets",
    "/budgets/notifications",
    "/billing/periods",
    "/datasets",
    "/experiments",
    "/runbooks",
    # /playground/models is not paged: it returns the workspace's route aliases (W1-G, B-10).
    "/evaluations/evaluators",
    "/mcp-registry",
    "/mcp-registry/tools",
    "/hub/models",
    # Wave 3.5 #30: the remaining capability-matrix lists (sort/search: test_lists.py).
    "/outcomes",
    "/evaluations/scores",
    "/guardrails",
    "/guardrails/events",
    "/tool-policies",
    "/agents",
    "/approvals",
    "/audit/events",
]

SKIP_PREFIXES = ("/admin/backup", "/mcp", "/gateway/", "/v1/chat", "/ingest/v1/signed")


def run(args: argparse.Namespace) -> int:
    base = args.base_url.rstrip("/")
    login = httpx.post(
        f"{base}/auth/login", json={"email": args.email, "password": args.password}, timeout=30
    )
    if login.status_code != 200:
        print(f"Sign-in failed ({login.status_code}): {login.text}")
        return 2
    headers = {"Authorization": f"Bearer {login.json()['api_key']}", "Connection": "close"}
    spec = httpx.get(f"{base}/openapi.json", timeout=30).json()

    checked, failures = 0, []
    for path, ops in sorted(spec["paths"].items()):
        get = ops.get("get")
        if get is None or "{" in path or path.startswith(SKIP_PREFIXES):
            continue
        if args.prefix and not path.startswith(args.prefix):
            continue
        if any(p.get("required") and p.get("in") == "query" for p in get.get("parameters", [])):
            continue
        checked += 1
        try:
            if path.endswith("/stream"):
                # Server-sent events stay open for minutes: check the status and the
                # first event, then hang up.
                with httpx.stream(
                    "GET", base + path, headers=headers, timeout=args.timeout
                ) as resp:
                    if resp.status_code >= 500:
                        failures.append(f"{path} → {resp.status_code}")
                    elif "text/event-stream" not in resp.headers.get("content-type", ""):
                        failures.append(f"{path} → not an event stream")
                    else:
                        next(resp.iter_raw(), None)
                continue
            resp = httpx.get(base + path, headers=headers, timeout=args.timeout)
            if resp.status_code >= 500:
                failures.append(f"{path} → {resp.status_code}")
        except httpx.HTTPError as exc:
            failures.append(f"{path} → {type(exc).__name__}: {exc}")

    print(f"{checked - len(failures)} of {checked} read endpoints returned without a server error")

    # Related context drawer (replaced the per-page posture endpoints).
    ctx = httpx.get(
        f"{base}/context", headers=headers, params={"entity": "workspace"}, timeout=args.timeout
    )
    items = ctx.json().get("items") if ctx.status_code == 200 else None
    if not (
        isinstance(items, list) and items and all("label" in i and "value" in i for i in items)
    ):
        failures.append(f"/context?entity=workspace → {ctx.status_code} {ctx.text[:120]}")
    bad = httpx.get(
        f"{base}/context", headers=headers, params={"entity": "nope"}, timeout=args.timeout
    )
    if bad.status_code != 422:
        failures.append(f"/context?entity=nope → {bad.status_code} (expected 422)")
    missing = httpx.get(
        f"{base}/context", headers=headers, params={"entity": "budget"}, timeout=args.timeout
    )
    if missing.status_code != 422:
        failures.append(f"/context?entity=budget without id → {missing.status_code} (expected 422)")
    print("related context: workspace items returned; bad entity and missing id refused")

    # Pagination standard: list endpoints honour ?limit and report X-Total-Count.
    paged_ok = 0
    for path in PAGED:
        try:
            resp = httpx.get(
                base + path, headers=headers, params={"limit": 1}, timeout=args.timeout
            )
        except httpx.HTTPError as exc:
            failures.append(f"{path} paging → {exc}")
            continue
        body = resp.json() if resp.status_code == 200 else None
        items = body if isinstance(body, list) else (body or {}).get("items")
        if path == "/agents" and isinstance(body, dict):
            items = body.get("agents")  # AgentListResponse keeps its own key
        if path == "/billing/chargeback-report" and isinstance(items, list) and items:
            items = items[0].get("breakdown", [])
        ok = (
            resp.status_code == 200
            and "x-total-count" in resp.headers
            and isinstance(items, list)
            and len(items) <= 1
        )
        if ok:
            paged_ok += 1
        else:
            failures.append(
                f"{path} paging → status {resp.status_code}, headers/limit not honoured"
            )
    print(f"{paged_ok} of {len(PAGED)} list endpoints honour ?limit and report X-Total-Count")
    for line in failures:
        print(f"  FAILED: {line}")
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8201")
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    parser.add_argument("--prefix", default="", help="Only check paths starting with this.")
    parser.add_argument("--timeout", type=float, default=60.0)
    return parser


@pytest.mark.live
def test_api_health(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"
