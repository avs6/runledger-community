"""End-to-end verification of Headroom route configuration, plus a short gateway pass (Wave 4, W4-D).

The full gateway replay (savings, cache-mode prefix, override, fail-open) is test_headroom.py.

Asserts against a running stack:

  1. Route CRUD with context_compiler_config.headroom: create with Headroom on (cache mode,
     the default), read it back, update the mode, and refuse an unknown mode or compressor
     (422). Headroom is off unless a route turns it on.
  2. Optional (RUNLEDGER_E2E_GATEWAY_URL + RUNLEDGER_E2E_MOCK_PROVIDER_PORT): real calls
     through gateway-rs show that
     - a tool-heavy request (a large JSON tool result) with X-RunLedger-Headroom: token is
       compressed: X-RunLedger-Decision says headroom=applied/token with headroom_saved > 0,
       the run's decision trace has the headroom outcome, and the gateway request record
       carries headroom_status / _mode / _tokens_before / _after / _saved and a dollar
       saving (the route's model has a test price);
     - cache mode without a session id falls back to token mode and says so;
     - X-RunLedger-Headroom: off skips the stage;
     - the stage fails open: a request that trips the input gate (a long run of one repeated
       character, which stalls Headroom) is still served (200), with the reason recorded.

Everything created is deleted at the end (set RUNLEDGER_E2E_KEEP=1 to inspect it in the UI).

Usage:
    pytest tests/e2e/test_headroom_config.py   (needs a running stack; see conftest.py)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from typing import Any

import httpx
import pytest
from conftest import E2EConfig

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OUTCOMES = {"applied", "skipped", "failed_open"}


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def __call__(self, ok: bool, label: str, detail: Any = "") -> bool:
        if ok:
            self.passed += 1
            print(f"  ✓ {label}")
        else:
            self.failures.append(label)
            print(f"  ✗ {label} {detail}")
        return ok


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


def tool_heavy(question: str, *, filler: str | None = None) -> list[dict[str, Any]]:
    rows = [
        {
            "request_id": f"req-{i:05d}",
            "status": "error" if i % 23 == 0 else "ok",
            "region": ["eu-west-1", "us-east-1", "ap-south-1"][i % 3],
            "latency_ms": 40 + (i * 7) % 300,
            "note": filler if (filler and i == 0) else "",
        }
        for i in range(400)
    ]
    return [
        {"role": "system", "content": "You are an operations assistant."},
        {"role": "user", "content": "List yesterday's requests."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "list_requests", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": json.dumps(rows)},
        {"role": "user", "content": question},
    ]


def header_fields(resp: httpx.Response) -> dict[str, str]:
    raw = resp.headers.get("x-runledger-decision") or ""
    return dict(re.findall(r"(headroom(?:_saved(?:_usd)?)?)=([^;\s]+)", raw))


def _wait(fn: Any, timeout: float = 20) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = fn()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(1)


def _live_calls(
    api: Api,
    check: Check,
    args: argparse.Namespace,
    session: str,
    raw_key: str,
    suffix: str,
    created: dict[str, list[str]],
) -> None:
    print("\n→ live gateway calls (applied, recorded, cache fallback, off, fail-open)")
    model = f"verify-headroom-model-{suffix}"
    alias = f"verify-headroom-live-{suffix}"
    price = api.call(
        "POST",
        "/providers/pricing",
        session,
        {
            "provider": "ollama",
            "model": model,
            "input_cost_per_1m": 1000,
            "output_cost_per_1m": 1000,
        },
    )
    check(price.status_code == 201, "test price created", price.text[:200])
    if price.status_code == 201:
        created["pricing"].append(price.json()["id"])
    route = api.call(
        "POST",
        "/gateway/routes",
        session,
        {
            "alias": alias,
            "provider": "ollama",
            "target_model": model,
            "context_compiler_enabled": True,
            "context_compiler_config": {"token_threshold": 0, "headroom": {"enabled": True}},
        },
    )
    check(route.status_code == 201, "live route with Headroom on created", route.text[:200])
    if route.status_code != 201:
        return
    created["routes"].append(route.json()["id"])

    def chat(
        messages: list[dict[str, Any]], workflow: str, header: str | None = None, **meta: Any
    ) -> httpx.Response:
        return httpx.post(
            f"{args.gateway_url.rstrip('/')}/gateway/chat/completions",
            headers={
                "Authorization": f"Bearer {raw_key}",
                **({"X-RunLedger-Headroom": header} if header else {}),
            },
            json={
                "model": alias,
                "messages": messages,
                "cache": False,
                "metadata": {"workflow": workflow, **meta},
            },
            timeout=60,
        )

    def record(workflow: str) -> dict[str, Any]:
        items = _wait(
            lambda: (
                api.call("GET", "/gateway/requests", session, params={"workflow": workflow})
                .json()
                .get("items")
            )
        )
        return items[0] if items else {}

    def trace(rec: dict[str, Any]) -> dict[str, Any]:
        if not rec.get("run_id"):
            return {}
        r = api.call("GET", f"/gateway/runs/{rec['run_id']}/decision", session)
        return (
            (r.json().get("decision") or {}).get("headroom") or {} if r.status_code == 200 else {}
        )

    # Applied and recorded.
    wf = f"verify-headroom-token-{suffix}"
    resp = chat(tool_heavy("Which request ids failed?"), wf, header="token")
    check(resp.status_code == 200, "tool-heavy request served", resp.text[:200])
    hdr = header_fields(resp)
    check(
        hdr.get("headroom") == "applied/token", "X-RunLedger-Decision: headroom=applied/token", hdr
    )
    check(int(hdr.get("headroom_saved") or 0) > 0, "X-RunLedger-Decision: headroom_saved > 0", hdr)
    rec = record(wf)
    check(rec.get("headroom_status") == "applied", "request record: headroom_status applied", rec)
    check(
        rec.get("headroom_mode") == "token",
        "request record: headroom_mode token",
        rec.get("headroom_mode"),
    )
    before, after = rec.get("headroom_tokens_before") or 0, rec.get("headroom_tokens_after") or 0
    check(0 < after < before, "request record: tokens after < before", (before, after))
    check(
        rec.get("headroom_tokens_saved") == before - after
        and str(rec.get("headroom_tokens_saved")) == hdr.get("headroom_saved"),
        "request record: tokens saved = before - after = header",
        (rec.get("headroom_tokens_saved"), hdr.get("headroom_saved")),
    )
    check(
        float(rec.get("headroom_cost_saved_usd") or 0) > 0,
        "request record: dollars saved > 0",
        rec.get("headroom_cost_saved_usd"),
    )
    hr = trace(rec)
    check(
        hr.get("status") == "applied"
        and hr.get("tokens_saved") == rec.get("headroom_tokens_saved"),
        "decision trace matches the record",
        hr,
    )

    # Cache mode (route default) without a session id: token-mode fallback, with the reason.
    wf = f"verify-headroom-cache-{suffix}"
    resp = chat(tool_heavy("Which request ids failed?"), wf)
    check(resp.status_code == 200, "cache-mode request served", resp.text[:200])
    rec = record(wf)
    check(
        rec.get("headroom_mode") == "token"
        and "no_session_id" in (rec.get("headroom_reason") or ""),
        "cache mode without a session id falls back to token mode and says why",
        (rec.get("headroom_mode"), rec.get("headroom_reason")),
    )

    # Per-request off.
    wf = f"verify-headroom-off-{suffix}"
    resp = chat(tool_heavy("How many requests?"), wf, header="off")
    check(resp.status_code == 200, "off-override request served", resp.text[:200])
    rec = record(wf)
    check(
        rec.get("headroom_status") != "applied",
        "X-RunLedger-Headroom: off skips the stage",
        rec.get("headroom_status"),
    )

    # Fail-open: the input gate protects a message Headroom would stall on; the request is served.
    wf = f"verify-headroom-gate-{suffix}"
    resp = chat(tool_heavy("Which failed?", filler="a" * 60_000), wf, header="token")
    check(
        resp.status_code == 200,
        "a request that trips the input gate is still served (fail-open)",
        resp.text[:200],
    )
    rec = record(wf)
    check(
        rec.get("headroom_status") in OUTCOMES,
        "its outcome is recorded",
        rec.get("headroom_status"),
    )
    check(
        "input_gate" in (rec.get("headroom_reason") or ""),
        "the reason names the input gate",
        rec.get("headroom_reason"),
    )


def run(args: argparse.Namespace) -> int:
    api = Api(args.base_url)
    check = Check()
    suffix = uuid.uuid4().hex[:8]

    login = api.call("POST", "/auth/login", body={"email": args.email, "password": args.password})
    if login.status_code != 200:
        print(f"Sign-in failed ({login.status_code}): {login.text}")
        return 2
    session = login.json()["api_key"]
    key_resp = api.call(
        "POST", "/settings/api-keys", session, {"name": f"verify-headroom-{suffix}"}
    )
    if key_resp.status_code not in (200, 201):
        print(f"API key creation failed ({key_resp.status_code}): {key_resp.text}")
        return 2
    key_id, raw_key = key_resp.json()["id"], key_resp.json()["key"]
    created: dict[str, list[str]] = {"routes": [], "pricing": []}

    try:
        print("\n→ route CRUD with context_compiler_config.headroom")
        alias = f"verify-headroom-{suffix}"
        r = api.call(
            "POST",
            "/gateway/routes",
            session,
            {
                "alias": alias,
                "provider": "ollama",
                "target_model": "llama3",
                "context_compiler_enabled": True,
                "context_compiler_config": {"headroom": {"enabled": True}},
            },
        )
        check(r.status_code == 201, "route with Headroom on created", r.text[:200])
        if r.status_code == 201:
            route_id = r.json()["id"]
            created["routes"].append(route_id)
            hr = (r.json().get("context_compiler_config") or {}).get("headroom") or {}
            check(hr.get("mode") == "cache", "mode defaults to cache", hr)
            check(hr.get("kompress") is True, "Kompress defaults on", hr)
            check(hr.get("verbosity_steering") is False, "verbosity steering defaults off", hr)
            got = api.call("GET", f"/gateway/routes/{route_id}", session)
            check(
                ((got.json().get("context_compiler_config") or {}).get("headroom") or {}).get(
                    "enabled"
                )
                is True,
                "route reads back with Headroom enabled",
                got.text[:200],
            )
            up = api.call(
                "PUT",
                f"/gateway/routes/{route_id}",
                session,
                {
                    "context_compiler_config": {
                        "headroom": {"enabled": True, "mode": "agent", "lossless_only": True}
                    }
                },
            )
            check(up.status_code == 200, "route updated to agent (lossless) mode", up.text[:200])
            mode = (
                ((up.json().get("context_compiler_config") or {}).get("headroom") or {}).get("mode")
                if up.status_code == 200
                else None
            )
            check(mode == "agent", "mode is now agent", mode)
            bad = api.call(
                "PUT",
                f"/gateway/routes/{route_id}",
                session,
                {"context_compiler_config": {"headroom": {"mode": "turbo"}}},
            )
            check(bad.status_code == 422, "an unknown mode is refused (422)", bad.status_code)
            bad = api.call(
                "PUT",
                f"/gateway/routes/{route_id}",
                session,
                {"context_compiler_config": {"headroom": {"compressors": ["nope"]}}},
            )
            check(bad.status_code == 422, "an unknown compressor is refused (422)", bad.status_code)
        off = api.call(
            "POST",
            "/gateway/routes",
            session,
            {"alias": f"{alias}-plain", "provider": "ollama", "target_model": "llama3"},
        )
        if off.status_code == 201:
            created["routes"].append(off.json()["id"])
            hr = (off.json().get("context_compiler_config") or {}).get("headroom") or {}
            check(not hr.get("enabled"), "Headroom is off on a route that doesn't turn it on", hr)

        if args.gateway_url and args.live_calls:
            _live_calls(api, check, args, session, raw_key, suffix, created)
        else:
            print(
                "\n→ live gateway calls skipped (set RUNLEDGER_E2E_GATEWAY_URL and RUNLEDGER_E2E_MOCK_PROVIDER_PORT)"
            )
    finally:
        if not args.keep:
            for rid in created["routes"]:
                api.call("DELETE", f"/gateway/routes/{rid}", session)
            for pid in created["pricing"]:
                api.call("DELETE", f"/providers/pricing/{pid}", session)
            api.call("DELETE", f"/settings/api-keys/{key_id}", session)

    print(f"\n{check.passed} passed, {len(check.failures)} failed")
    return 1 if check.failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8201")
    parser.add_argument("--gateway-url", default=None)
    parser.add_argument("--email", default="admin@runledger.local")
    parser.add_argument("--password", default="runledger")
    parser.add_argument("--keep", action="store_true", help="Keep what was created")
    parser.add_argument(
        "--live-calls",
        action="store_true",
        help="Make real gateway calls (needs an ollama provider that answers, e.g. the mock)",
    )
    return parser


@pytest.mark.live
def test_headroom_config(e2e: E2EConfig) -> None:
    assert run(e2e.args(build_parser())) == 0, "a check failed: see the captured output"


if __name__ == "__main__":
    raise SystemExit(run(build_parser().parse_args()))
