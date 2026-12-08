#!/usr/bin/env python3
"""End-of-stream stall seen by a client, the way tests/e2e/test_gateway_admin.py measures it:
time from the ``data: [DONE]`` line to the end of the response, per streamed call.

Run inside the compose network (``docker exec w5measure-bench python -P ...``): from a
Windows host, Docker Desktop's port proxy acknowledges at once and hides a Nagle stall.

    python -P stream_end_probe.py --ctx /tmp/w5ctx.json --n 50
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import httpx


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ctx", required=True)
    ap.add_argument("--gateway", default="http://gateway:8210")
    ap.add_argument("--alias", default="bench-direct")
    ap.add_argument("--n", type=int, default=50)
    args = ap.parse_args()
    key = json.loads(Path(args.ctx).read_text(encoding="utf-8"))["raw_key"]
    gaps: list[float] = []
    with httpx.Client(timeout=30) as client:
        for i in range(args.n + 5):
            with client.stream(
                "POST",
                f"{args.gateway}/gateway/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": args.alias,
                    "messages": [{"role": "user", "content": "ping"}],
                    "stream": True,
                    "cache": False,
                },
            ) as resp:
                done_at = None
                for line in resp.iter_lines():
                    if line.strip() == "data: [DONE]":
                        done_at = time.perf_counter()
                ended = time.perf_counter()
            if i >= 5 and done_at is not None:  # first 5 warm up
                gaps.append((ended - done_at) * 1000)
    gaps.sort()
    print(
        json.dumps(
            {
                "n": len(gaps),
                "p50_ms": round(statistics.median(gaps), 2),
                "p99_ms": round(gaps[min(len(gaps) - 1, int(len(gaps) * 0.99))], 2),
                "max_ms": round(gaps[-1], 2),
            }
        )
    )


if __name__ == "__main__":
    main()
