#!/usr/bin/env python3
"""Create (or delete) the spike's workload on the w5measure stack, through the public API.

Signs in as the development bootstrap admin and creates a workload API key, a price for
the mock model, one pre-call guardrail (the built-in financial-advice filter, so the
guardrail step does real work) and three routes on the ``ollama`` provider, whose
OLLAMA_BASE_URL points at tests/e2e/helpers/mock_openai_provider.py:

  bench-direct     plain route (direct_http)
  bench-semantic   same, with the semantic cache on

Writes the ids and the raw key to --ctx (keep it outside the repository). ``--delete``
removes everything listed in --ctx.

    python setup_workload.py --api http://api:8000 --ctx /tmp/w5ctx.json
    python setup_workload.py --api http://api:8000 --ctx /tmp/w5ctx.json --delete
"""

from __future__ import annotations

import argparse
import json
import uuid
from pathlib import Path

import httpx

MODEL = "w5-bench-model"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://api:8000")
    ap.add_argument("--email", default="admin@runledger.local")
    ap.add_argument("--password", default="runledger")
    ap.add_argument("--ctx", required=True)
    ap.add_argument("--delete", action="store_true")
    args = ap.parse_args()

    api = httpx.Client(base_url=args.api, timeout=30)
    login = api.post("/auth/login", json={"email": args.email, "password": args.password})
    login.raise_for_status()
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}
    ctx_path = Path(args.ctx)

    if args.delete:
        ctx = json.loads(ctx_path.read_text())
        for rid in ctx["routes"].values():
            print("route", api.delete(f"/gateway/routes/{rid}", headers=session).status_code)
        print(
            "guardrail",
            api.delete(f"/guardrails/{ctx['guardrail_id']}", headers=session).status_code,
        )
        print(
            "pricing",
            api.delete(f"/providers/pricing/{ctx['pricing_id']}", headers=session).status_code,
        )
        print("key", api.delete(f"/settings/api-keys/{ctx['key_id']}", headers=session).status_code)
        return

    suffix = uuid.uuid4().hex[:6]
    key = api.post("/settings/api-keys", headers=session, json={"name": f"w5-bench-{suffix}"})
    key.raise_for_status()
    price = api.post(
        "/providers/pricing",
        headers=session,
        json={
            "provider": "ollama",
            "model": MODEL,
            "input_cost_per_1m": 1,
            "output_cost_per_1m": 2,
        },
    )
    price.raise_for_status()
    guardrail = api.post(
        "/guardrails",
        headers=session,
        json={
            "name": f"w5 financial advice {suffix}",
            "mode": "pre_call",
            "rule_type": "builtin_filter",
            "template_id": "denied_financial_advice",
        },
    )
    guardrail.raise_for_status()
    routes = {}
    for alias, extra in (
        ("bench-direct", {}),
        ("bench-semantic", {"semantic_cache_enabled": True}),
    ):
        r = api.post(
            "/gateway/routes",
            headers=session,
            json={"alias": alias, "provider": "ollama", "target_model": MODEL, **extra},
        )
        r.raise_for_status()
        routes[alias] = r.json()["id"]
    ctx = {
        "key_id": key.json()["id"],
        "raw_key": key.json()["key"],
        "admin_session": login.json()["api_key"],
        "pricing_id": price.json()["id"],
        "guardrail_id": guardrail.json()["id"],
        "routes": routes,
        "model": MODEL,
    }
    ctx_path.write_text(json.dumps(ctx, indent=2))
    print(
        json.dumps(
            {k: v for k, v in ctx.items() if k not in ("raw_key", "admin_session")}, indent=2
        )
    )


if __name__ == "__main__":
    main()
