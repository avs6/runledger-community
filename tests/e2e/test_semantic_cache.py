"""End-to-end verification of the semantic cache through the gateway (Wave 5.5 #19).

A paraphrase of an answered request is served from the semantic cache (embedding-svc +
Qdrant, behind semantic-cache-svc) instead of the provider:

  1. Signs in, mints a workload key, creates a route for a unique alias with the semantic
     cache on.
  2. A first request misses (``cache=miss`` in the decision header) and is answered by the
     mock provider; its finalize stores the answer.
  3. A paraphrase (same text, another numbered suffix) is answered from the cache:
     ``x-runledger-cache: semantic``, the stored answer, and no new provider call.
  4. Eight paraphrases sent at once are all hits: semantic-cache-svc calls Qdrant with the
     async client, so concurrent lookups don't serialize (their timings are printed).
  5. ``"cache": false`` opts out: the provider answers again.

Needs the gateway (RUNLEDGER_E2E_GATEWAY_URL), the mock provider
(RUNLEDGER_E2E_MOCK_PROVIDER_PORT, the gateway's OLLAMA_BASE_URL pointing at it) and the
optimization services (embedding-svc, semantic-cache-svc, Qdrant). Everything created is
deleted at the end; the cached vectors are scoped to the deleted key and expire.
"""

from __future__ import annotations

import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

pytestmark = pytest.mark.live

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PROMPT = "Summarize the quarterly revenue report for the board meeting, ticket {suffix} #{n}"


def test_semantic_cache(e2e: E2EConfig) -> None:
    if not e2e.gateway_url or not e2e.mock_provider_url:
        pytest.skip("needs RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT")
    api = httpx.Client(base_url=e2e.api_url, timeout=30)
    gateway = e2e.gateway_url.rstrip("/")
    mock = e2e.mock_provider_url.rstrip("/")
    suffix = uuid.uuid4().hex[:8]
    alias = f"verify-semantic-{suffix}"
    model = f"{alias}-model"
    created: dict[str, list[str]] = {"routes": [], "keys": []}

    login = api.post("/auth/login", json={"email": e2e.admin_email, "password": e2e.admin_password})
    assert login.status_code == 200, login.text
    session = {"Authorization": f"Bearer {login.json()['api_key']}"}

    def chat(n: int, *, cache: bool = True) -> tuple[httpx.Response, float]:
        started = time.perf_counter()
        resp = httpx.post(
            f"{gateway}/gateway/chat/completions",
            headers={"Authorization": f"Bearer {raw_key}"},
            json={
                "model": alias,
                "messages": [{"role": "user", "content": PROMPT.format(suffix=suffix, n=n)}],
                "cache": cache,
            },
            timeout=60,
        )
        return resp, (time.perf_counter() - started) * 1000

    def provider_calls() -> int:
        r = httpx.get(f"{mock}/_received", params={"model": model}, timeout=10)
        assert r.status_code == 200, r.text
        return len(r.json()["items"])

    try:
        # ── 1. setup ────────────────────────────────────────────────────────
        key = api.post("/settings/api-keys", headers=session, json={"name": f"verify-{alias}"})
        assert key.status_code in (200, 201), key.text
        created["keys"].append(key.json()["id"])
        raw_key = key.json()["key"]
        route = api.post(
            "/gateway/routes",
            headers=session,
            json={
                "alias": alias,
                "provider": "ollama",
                "target_model": model,
                "semantic_cache_enabled": True,
            },
        )
        assert route.status_code == 201, route.text
        assert route.json().get("semantic_cache_enabled") is True, route.text
        created["routes"].append(route.json()["id"])
        print("✓ key and a route with the semantic cache on")

        # ── 2. the first request misses and is stored ───────────────────────
        first, first_ms = chat(1)
        for _ in range(20):  # the route reaches gateway-rs through the snapshot
            if first.status_code == 200:
                break
            time.sleep(0.5)
            first, first_ms = chat(1)
        assert first.status_code == 200, first.text
        assert "x-runledger-cache" not in first.headers, dict(first.headers)
        assert "cache=miss" in first.headers.get("x-runledger-decision", ""), first.headers
        answer = first.json()["choices"][0]["message"]["content"]
        print(f"✓ first request misses and is answered by the provider ({first_ms:.0f} ms)")

        # ── 3. a paraphrase is a semantic hit ───────────────────────────────
        calls_before = provider_calls()
        hit: httpx.Response | None = None
        hit_ms = 0.0
        # The finalize stores the answer asynchronously. Each attempt is a new paraphrase:
        # a miss is answered by the provider and stored, and a retry of the same text
        # would be an exact-cache hit.
        for n in range(100, 120):
            hit, hit_ms = chat(n)
            if hit.headers.get("x-runledger-cache") == "semantic":
                break
            time.sleep(0.5)
            calls_before = provider_calls()
        assert hit is not None and hit.status_code == 200, hit.text if hit else None
        assert hit.headers.get("x-runledger-cache") == "semantic", dict(hit.headers)
        assert hit.json()["choices"][0]["message"]["content"] == answer
        assert provider_calls() == calls_before, "a semantic hit must not call the provider"
        print(f"✓ a paraphrase is served from the semantic cache ({hit_ms:.0f} ms)")

        # ── 4. concurrent paraphrases are all hits ──────────────────────────
        with ThreadPoolExecutor(max_workers=8) as pool:
            results: list[tuple[httpx.Response, float]] = list(pool.map(chat, range(3, 11)))
        kinds = [r.headers.get("x-runledger-cache") for r, _ in results]
        assert kinds == ["semantic"] * 8, kinds
        timings: list[Any] = sorted(round(ms) for _, ms in results)
        assert provider_calls() == calls_before
        print(f"✓ 8 concurrent paraphrases are all hits (ms, sorted: {timings})")

        # ── 5. cache: false opts out ────────────────────────────────────────
        off, _ = chat(11, cache=False)
        assert off.status_code == 200, off.text
        assert "x-runledger-cache" not in off.headers, dict(off.headers)
        assert provider_calls() == calls_before + 1
        print("✓ cache: false is answered by the provider")
    finally:
        if not e2e.keep:
            for rid in created["routes"]:
                api.delete(f"/gateway/routes/{rid}", headers=session)
            for kid in created["keys"]:
                api.delete(f"/settings/api-keys/{kid}", headers=session)
