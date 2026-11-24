#!/usr/bin/env python3
"""Verify the dashboard's information architecture (review W2-A) against a running web app.

Asserts that every old page URL redirects to the page and tab that holds it now, keeping the
query string, and that the six sidebar areas' pages answer. Redirects run before sign-in, so
no credentials are needed; pages behind sign-in only need to answer without a server error.

    python scripts/run_demo.py verify-ia [--web-url http://localhost:3201]
"""

from __future__ import annotations

import argparse
import sys
from urllib.parse import parse_qs, urlparse

import httpx

# old URL (with a query) -> (path, query params that must be on the target)
REDIRECTS: dict[str, tuple[str, dict[str, str]]] = {
    "/sessions?end_user_id=u1": ("/runs", {"tab": "sessions", "end_user_id": "u1"}),
    "/request-explorer?model=m1": ("/runs", {"tab": "requests", "model": "m1"}),
    "/model-scorecards": ("/model-usage", {"tab": "scorecards"}),
    "/engineering?range=7d": ("/model-usage", {"tab": "engineering", "range": "7d"}),
    "/analytics/breakdown": ("/analytics", {}),
    "/dashboard": ("/analytics", {"scope": "workspace"}),
    "/provider-profiles": ("/gateway", {"tab": "providers"}),
    "/team-models": ("/gateway", {"tab": "providers"}),
    "/ai-hub": ("/gateway", {"tab": "catalog"}),
    "/rate-limits": ("/gateway", {"tab": "rate-limits"}),
    "/response-cache": ("/gateway", {"tab": "cache"}),
    "/budget-tiers": ("/gateway", {"tab": "advanced"}),
    "/mcp": ("/mcp-registry", {"tab": "setup"}),
    "/tool-policies": ("/tool-registry", {"tab": "policies"}),
    "/datasets": ("/evaluation", {"tab": "datasets"}),
    "/experiments?mode=replay": ("/evaluation", {"tab": "experiments", "mode": "replay"}),
    "/replay/abc": ("/experiments/abc", {}),
    "/workflows/w1/runs/r1": ("/runs/r1", {}),
    "/billing-summary": ("/billing", {"tab": "summary"}),
    "/ledger": ("/settings", {"tab": "compliance"}),
    "/projects": ("/workspace", {}),
    "/org-settings?tab=slack": ("/organization", {"tab": "slack"}),
    "/plugins": ("/onboarding", {"section": "connections"}),
}

AREA_PAGES = [
    "/workflows",
    "/agents",
    "/prompts",
    "/evaluation",
    "/runs",
    "/analytics",
    "/model-usage",
    "/gateway",
    "/guardrails",
    "/api-keys",
    "/tool-registry",
    "/mcp-registry",
    "/budgets",
    "/billing",
    "/organization",
    "/help",
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-url", default="http://localhost:3201")
    args = parser.parse_args()
    base = args.web_url.rstrip("/")
    failures: list[str] = []
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        for old, (path, want) in REDIRECTS.items():
            r = client.get(base + old)
            if r.status_code not in (301, 302, 307, 308):
                failures.append(f"{old}: expected a redirect, got {r.status_code}")
                continue
            target = urlparse(r.headers.get("location", ""))
            query = {k: v[0] for k, v in parse_qs(target.query).items()}
            if target.path != path:
                failures.append(f"{old}: redirected to {target.path}, expected {path}")
            for k, v in want.items():
                if query.get(k) != v:
                    failures.append(f"{old}: {k}={query.get(k)!r}, expected {v!r}")
        for page in AREA_PAGES:
            r = client.get(base + page)
            if r.status_code >= 500:
                failures.append(f"{page}: {r.status_code}")
    for f in failures:
        print(f"FAIL {f}")
    total = len(REDIRECTS) + len(AREA_PAGES)
    print(f"verify-ia: {total - len(failures)}/{total} checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
