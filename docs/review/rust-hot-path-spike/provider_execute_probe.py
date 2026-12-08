#!/usr/bin/env python3
"""Time the API's internal gateway endpoints directly, as gateway-rs calls them.

Two uses in the spike:

* ``preflight``: POST /gateway/runtime/internal/preflight with the workload key, the
  same body gateway-rs sends (the HTTP hop on its own, no provider).
* ``provider-execute``: POST /gateway/runtime/internal/provider-execute for a route,
  plain or streamed. This is exactly the hop gateway-rs makes for a step whose
  execution_mode is python_adapter (the API runs the provider adapter and relays the
  answer). No route in the current code can be pointed at a mock *and* take that
  mode (see the spike page), so the python_adapter cost is measured here, on the real
  endpoint, against the same mock, and added to the direct_http path.

Sequential requests over one keep-alive connection (sync httpx: its own cost is
~0.3 ms, the async client's ~0.7 ms with a noisy tail). Writes a JSON summary.

    python provider_execute_probe.py --mode provider-execute --stream --n 1000 --ctx /tmp/w5ctx.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import httpx

ADMIN_SECRET = "w5measure-admin-secret-0123456789abcdef"
MESSAGES = [
    {"role": "user", "content": "Summarize what an AI FinOps control plane does in 3 bullets."}
]


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return round(s[min(len(s) - 1, max(0, int(round(q * len(s) + 0.5)) - 1))], 3)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://api:8000")
    ap.add_argument("--mock", default="http://mock:11990/v1/chat/completions")
    ap.add_argument("--ctx", required=True)
    ap.add_argument("--mode", choices=["preflight", "provider-execute", "mock"], required=True)
    ap.add_argument("--stream", action="store_true")
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--warmup", type=int, default=30)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    ctx = json.loads(Path(args.ctx).read_text())
    headers = {"X-Admin-Secret": ADMIN_SECRET}

    if args.mode == "preflight":
        url = f"{args.api}/gateway/runtime/internal/preflight"
        body = {
            "raw_key": ctx["raw_key"],
            "body": {"model": "bench-direct", "messages": MESSAGES, "cache": False},
            "client_ip": "172.18.0.10",
        }
    elif args.mode == "provider-execute":
        url = f"{args.api}/gateway/runtime/internal/provider-execute"
        body = {
            "route_id": ctx["routes"]["bench-direct"],
            "request_body": {"model": ctx["model"], "messages": MESSAGES, "stream": args.stream},
            "stream": args.stream,
            # None, as gateway-rs sends for a route without a timeout. With a timeout set,
            # a streamed call raises at the end of the stream (ContextVar token reset in
            # another Context, gateway_providers.timeout_override) and the API drops the
            # connection after [DONE]; see the spike page.
            "timeout_ms": None,
        }
    else:
        url, headers = args.mock, {}
        body = {"model": ctx["model"], "messages": MESSAGES, "stream": args.stream}

    lat: list[float] = []
    ttfb: list[float] = []
    statuses: dict[int, int] = {}
    with httpx.Client(timeout=60) as client:
        for i in range(args.warmup + args.n):
            t0 = time.perf_counter()
            first = None
            with client.stream("POST", url, headers=headers, json=body) as resp:
                for _ in resp.iter_raw():
                    if first is None:
                        first = time.perf_counter()
                status = resp.status_code
            t1 = time.perf_counter()
            if i < args.warmup:
                continue
            statuses[status] = statuses.get(status, 0) + 1
            lat.append((t1 - t0) * 1000)
            ttfb.append(((first or t1) - t0) * 1000)
    summary = {
        "mode": args.mode,
        "stream": args.stream,
        "n": args.n,
        "statuses": statuses,
        "p50_ms": pct(lat, 0.5),
        "p95_ms": pct(lat, 0.95),
        "p99_ms": pct(lat, 0.99),
        "mean_ms": round(statistics.fmean(lat), 3),
        "p50_ttfb_ms": pct(ttfb, 0.5),
        "p99_ttfb_ms": pct(ttfb, 0.99),
    }
    print(json.dumps(summary))
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
