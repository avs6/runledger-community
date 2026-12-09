#!/usr/bin/env python3
"""
Gateway benchmark driver.

Drives a workload through the RunLedger gateway, optionally compares it to a direct
provider endpoint, and prints a compact summary plus a JSON manifest.

Example:
    python scripts/ops/bench/run_benchmark.py \
        --base-url http://localhost:8210 \
        --api-key rl_... \
        --alias chat \
        --repeat 30 \
        --concurrency 5 \
        --provider-url https://api.openai.com/v1/chat/completions \
        --provider-auth-header Authorization \
        --provider-auth-value "Bearer sk-..." \
        --provider-model gpt-4o-mini

Scenarios the Wave 5 measurement spike uses (docs/review/rust-hot-path-spike.html):

    # exact-cache hits: one warm-up miss stores the answer, then every request hits
    ... --cache --warmup 1 --expect-cache exact
    # semantic-cache hits: a numbered suffix defeats the exact cache, not the semantic one
    ... --cache --semantic-cache --unique-suffix " ({i})" --warmup 1 --expect-cache semantic
    # streamed call: time to first byte and to the end of the stream
    ... --stream
    # saturation: closed loop for 30 s at 16 in flight
    ... --duration-seconds 30 --concurrency 16

Connections are reused across requests (one client per run, as SDKs do), so the numbers
are the gateway's cost, not TCP setup; --client-per-request restores the old behaviour.

One Python client process tops out near 1,500 requests/s and gets slower per request as
concurrency grows (at 16-32 in flight it measured the client, not the gateway). Past about
8 in flight use --processes: the in-flight requests are split across that many worker
processes, which start together, and their results are merged into one manifest.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import multiprocessing
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

WORKLOADS: dict[str, list[dict[str, str]]] = {
    "smoke": [
        {"role": "user", "content": "Summarize what an AI FinOps control plane does in 3 bullets."}
    ],
    "routing": [
        {
            "role": "user",
            "content": "Explain how fallback routing and latency-based selection work in 5 bullets.",
        }
    ],
    "passthrough": [
        {
            "role": "user",
            "content": "Return a short checklist for testing a gateway pass-through endpoint.",
        }
    ],
}


class _Body:
    """Request body for index ``i`` (picklable, so worker processes can build bodies)."""

    def __init__(
        self,
        model: str,
        messages: list[dict[str, str]],
        unique_suffix: str | None,
        extra: dict[str, Any],
        index_offset: int = 0,
    ) -> None:
        self.model, self.messages, self.unique_suffix = model, messages, unique_suffix
        self.extra, self.index_offset = extra, index_offset

    def shifted(self, offset: int) -> _Body:
        return _Body(self.model, self.messages, self.unique_suffix, self.extra, offset)

    def __call__(self, index: int) -> dict[str, Any]:
        messages = self.messages
        if self.unique_suffix is not None:
            last = dict(messages[-1])
            suffix = self.unique_suffix.replace("{i}", str(self.index_offset + index))
            last["content"] = last["content"] + suffix
            messages = [*messages[:-1], last]
        return {"model": self.model, "messages": messages, **self.extra}


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return round(ordered[index], 2)


def _summarize(
    latencies_ms: list[float],
    *,
    ok: int,
    started: str,
    ended: str,
    ttfb_ms: list[float] | None = None,
) -> dict[str, Any]:
    wall_seconds = (
        datetime.fromisoformat(ended).timestamp() - datetime.fromisoformat(started).timestamp()
    )
    throughput_rps = round(ok / wall_seconds, 3) if wall_seconds > 0 else 0.0
    summary: dict[str, Any] = {
        "ok": ok,
        "request_count": len(latencies_ms),
        "wall_seconds": round(wall_seconds, 2),
        "throughput_rps": throughput_rps,
        "throughput_rpm": round(throughput_rps * 60, 3),
        "p50_latency_ms": _percentile(latencies_ms, 0.50),
        "p95_latency_ms": _percentile(latencies_ms, 0.95),
        "p99_latency_ms": _percentile(latencies_ms, 0.99),
        "avg_latency_ms": round(statistics.fmean(latencies_ms), 2) if latencies_ms else None,
    }
    if ttfb_ms:
        summary["p50_ttfb_ms"] = _percentile(ttfb_ms, 0.50)
        summary["p99_ttfb_ms"] = _percentile(ttfb_ms, 0.99)
    return summary


class _Result:
    __slots__ = ("cache", "latency_ms", "ok", "status", "ttfb_ms")

    def __init__(
        self, latency_ms: float, ttfb_ms: float | None, status: int, cache: str | None
    ) -> None:
        self.latency_ms = round(latency_ms, 3)
        self.ttfb_ms = None if ttfb_ms is None else round(ttfb_ms, 3)
        self.status = status
        self.ok = status < 400
        self.cache = cache


async def _run_requests(
    *,
    url: str,
    headers: dict[str, str],
    body_factory,
    repeat: int,
    concurrency: int,
    timeout_seconds: float,
    stream: bool = False,
    duration_seconds: float | None = None,
    client_per_request: bool = False,
) -> list[_Result]:
    """Run ``repeat`` requests (or a closed loop for ``duration_seconds``) with at most
    ``concurrency`` in flight. Streams are read to the end; ttfb is the first body chunk."""
    limits = httpx.Limits(
        max_connections=max(1, concurrency), max_keepalive_connections=max(1, concurrency)
    )
    shared = (
        None if client_per_request else httpx.AsyncClient(timeout=timeout_seconds, limits=limits)
    )
    results: list[_Result] = []
    counter = iter(range(10**9))

    async def once(index: int) -> _Result:
        client = shared or httpx.AsyncClient(timeout=timeout_seconds)
        try:
            started = time.perf_counter()
            ttfb = None
            if stream:
                async with client.stream(
                    "POST", url, headers=headers, json=body_factory(index)
                ) as resp:
                    async for _chunk in resp.aiter_raw():
                        if ttfb is None:
                            ttfb = (time.perf_counter() - started) * 1000
                    status, cache = resp.status_code, resp.headers.get("x-runledger-cache")
            else:
                resp = await client.post(url, headers=headers, json=body_factory(index))
                status, cache = resp.status_code, resp.headers.get("x-runledger-cache")
            return _Result((time.perf_counter() - started) * 1000, ttfb, status, cache)
        except httpx.HTTPError:
            return _Result((time.perf_counter() - started) * 1000, None, 599, None)
        finally:
            if shared is None:
                await client.aclose()

    async def worker(deadline: float | None, quota: list[int]) -> None:
        while True:
            if deadline is not None:
                if time.perf_counter() >= deadline:
                    return
            else:
                if quota[0] <= 0:
                    return
                quota[0] -= 1
            results.append(await once(next(counter)))

    deadline = time.perf_counter() + duration_seconds if duration_seconds else None
    quota = [repeat]
    try:
        await asyncio.gather(*(worker(deadline, quota) for _ in range(max(1, concurrency))))
    finally:
        if shared is not None:
            await shared.aclose()
    return results


def _child_run(start_at: float, kwargs: dict[str, Any]) -> tuple[list[_Result], float]:
    """One worker process: wait for the common start, run its share, and say when it
    finished (so pool shutdown is not counted in the measured window)."""
    time.sleep(max(0.0, start_at - time.time()))
    results = asyncio.run(_run_requests(**kwargs))
    return results, time.time()


def _split(total: int, parts: int) -> list[int]:
    return [total // parts + (1 if i < total % parts else 0) for i in range(parts)]


async def _run_spread(processes: int, **kwargs: Any) -> tuple[list[_Result], str, str]:
    """Run ``_run_requests`` in ``processes`` worker processes (one when 1) and merge.

    Returns the results and the ISO start/end of the measured window: the workers wait
    for a common start time, so their closed loops overlap."""
    processes = max(1, min(processes, kwargs["concurrency"]))
    if processes == 1:
        started = datetime.now(UTC).isoformat()
        results = await _run_requests(**kwargs)
        return results, started, datetime.now(UTC).isoformat()
    start_at = time.time() + 2.0  # room for the workers to start and import httpx
    shares = []
    for i, (conc, rep) in enumerate(
        zip(
            _split(kwargs["concurrency"], processes),
            _split(kwargs["repeat"], processes),
            strict=True,
        )
    ):
        # Distinct request indexes per worker, below the warm-up range (10**8).
        body = kwargs["body_factory"].shifted(i * 10**7)
        shares.append({**kwargs, "concurrency": conc, "repeat": rep, "body_factory": body})
    loop = asyncio.get_running_loop()
    with ProcessPoolExecutor(processes, mp_context=multiprocessing.get_context("spawn")) as pool:
        parts = await asyncio.gather(
            *(loop.run_in_executor(pool, _child_run, start_at, share) for share in shares)
        )
    started = datetime.fromtimestamp(start_at, UTC).isoformat()
    ended = datetime.fromtimestamp(max(end for _, end in parts), UTC).isoformat()
    return [r for results, _ in parts for r in results], started, ended


def _parse_headers(items: list[str]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in items:
        name, _, value = item.partition(":")
        headers[name.strip()] = value.strip()
    return headers


async def main_async() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8210")
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--alias", required=True, help="Gateway alias to target")
    ap.add_argument("--profile", default="baseline")
    ap.add_argument("--workload", default="smoke", choices=list(WORKLOADS))
    ap.add_argument("--repeat", type=int, default=10)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument(
        "--processes",
        type=int,
        default=1,
        help="Split the in-flight requests across this many client processes (one Python "
        "process saturates near 1,500 req/s; use about one per 4-8 in flight)",
    )
    ap.add_argument("--cache", action="store_true")
    ap.add_argument("--semantic-cache", action="store_true")
    ap.add_argument("--context-compiler", action="store_true")
    ap.add_argument(
        "--stream", action="store_true", help="Send stream=true and read the SSE body to the end"
    )
    ap.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="NAME:VALUE",
        help="Extra request header, e.g. 'X-RunLedger-Headroom: token' (repeatable)",
    )
    ap.add_argument(
        "--unique-suffix",
        default=None,
        help="Append this to the last message, with {i} replaced by the request index "
        "(defeats the exact cache)",
    )
    ap.add_argument("--warmup", type=int, default=0, help="Requests sent first and not measured")
    ap.add_argument(
        "--expect-cache",
        default=None,
        choices=["exact", "semantic"],
        help="Count a request as ok only if X-RunLedger-Cache equals this",
    )
    ap.add_argument(
        "--duration-seconds",
        type=float,
        default=None,
        help="Closed loop for this long instead of --repeat",
    )
    ap.add_argument(
        "--client-per-request",
        action="store_true",
        help="New HTTP client (and connection) per request",
    )
    ap.add_argument("--timeout-seconds", type=float, default=120.0)
    ap.add_argument("--provider-url", default=None, help="Optional direct provider comparison URL")
    ap.add_argument("--provider-auth-header", default="Authorization")
    ap.add_argument("--provider-auth-value", default=None)
    ap.add_argument(
        "--provider-model", default=None, help="Provider model name for direct comparison"
    )
    ap.add_argument("--out", default=None, help="Optional path to write JSON manifest")
    ap.add_argument(
        "--raw-out", default=None, help="Optional path to write per-request results (JSON lines)"
    )
    args = ap.parse_args()

    gateway_url = f"{args.base_url.rstrip('/')}/gateway/chat/completions"
    gateway_headers = {
        "Authorization": f"Bearer {args.api_key}",
        "Content-Type": "application/json",
        **_parse_headers(args.header),
    }
    base_messages = WORKLOADS[args.workload]

    stream_flag: dict[str, Any] = {"stream": True} if args.stream else {}
    gateway_body = _Body(
        args.alias,
        base_messages,
        args.unique_suffix,
        {
            "cache": args.cache,
            "semantic_cache": args.semantic_cache,
            "context_compiler": args.context_compiler,
            **stream_flag,
        },
    )

    common = {
        "timeout_seconds": args.timeout_seconds,
        "stream": args.stream,
        "client_per_request": args.client_per_request,
    }
    if args.warmup:
        # Warm-up requests use indexes past the measured ones, so a semantic warm-up
        # stores an entry the measured requests then hit.
        await _run_requests(
            url=gateway_url,
            headers=gateway_headers,
            body_factory=gateway_body.shifted(10**8),
            repeat=args.warmup,
            concurrency=1,
            **common,
        )

    results, started, ended = await _run_spread(
        args.processes,
        url=gateway_url,
        headers=gateway_headers,
        body_factory=gateway_body,
        repeat=args.repeat,
        concurrency=args.concurrency,
        duration_seconds=args.duration_seconds,
        **common,
    )

    def counted(r: _Result) -> bool:
        return r.ok and (args.expect_cache is None or r.cache == args.expect_cache)

    gateway_latencies = [r.latency_ms for r in results]
    statuses: dict[str, int] = {}
    caches: dict[str, int] = {}
    for r in results:
        statuses[str(r.status)] = statuses.get(str(r.status), 0) + 1
        caches[r.cache or "none"] = caches.get(r.cache or "none", 0) + 1

    manifest: dict[str, Any] = {
        "profile": args.profile,
        "alias": args.alias,
        "workload": args.workload,
        "repeat": args.repeat,
        "duration_seconds": args.duration_seconds,
        "concurrency": args.concurrency,
        "processes": max(1, min(args.processes, args.concurrency)),
        "cache": args.cache,
        "semantic_cache": args.semantic_cache,
        "context_compiler": args.context_compiler,
        "stream": args.stream,
        "headers": sorted(_parse_headers(args.header)),
        "warmup": args.warmup,
        "expect_cache": args.expect_cache,
        "started": started,
        "ended": ended,
        "status_counts": statuses,
        "cache_header_counts": caches,
        "gateway": _summarize(
            gateway_latencies,
            ok=sum(1 for r in results if counted(r)),
            started=started,
            ended=ended,
            ttfb_ms=[r.ttfb_ms for r in results if r.ttfb_ms is not None],
        ),
    }

    if args.provider_url and args.provider_model:
        if not args.provider_auth_value:
            raise SystemExit("--provider-auth-value is required when --provider-url is set")
        provider_headers = {
            args.provider_auth_header: args.provider_auth_value,
            "Content-Type": "application/json",
        }

        provider_body = _Body(args.provider_model, base_messages, args.unique_suffix, stream_flag)
        provider_results, provider_started, provider_ended = await _run_spread(
            args.processes,
            url=args.provider_url,
            headers=provider_headers,
            body_factory=provider_body,
            repeat=args.repeat,
            concurrency=args.concurrency,
            duration_seconds=args.duration_seconds,
            **common,
        )
        provider_summary = _summarize(
            [r.latency_ms for r in provider_results],
            ok=sum(1 for r in provider_results if r.ok),
            started=provider_started,
            ended=provider_ended,
            ttfb_ms=[r.ttfb_ms for r in provider_results if r.ttfb_ms is not None],
        )
        manifest["provider"] = provider_summary
        overhead: dict[str, Any] = {}
        for q in ("p50", "p95", "p99"):
            g = manifest["gateway"].get(f"{q}_latency_ms")
            p = provider_summary.get(f"{q}_latency_ms")
            if g is not None and p is not None:
                overhead[f"{q}_overhead_ms"] = round(g - p, 2)
        provider_p95 = provider_summary.get("p95_latency_ms")
        if overhead.get("p95_overhead_ms") is not None and provider_p95:
            overhead["p95_overhead_pct"] = round(overhead["p95_overhead_ms"] / provider_p95, 4)
        manifest["gateway_vs_provider"] = overhead

    print("\nGateway benchmark summary")
    print("-" * 60)
    print(f"  status: {statuses}  cache header: {caches}")
    for section in ("gateway", "provider", "gateway_vs_provider"):
        if section not in manifest:
            continue
        print(section)
        for key, value in manifest[section].items():
            print(f"  {key:>20}: {value}")

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"\nWrote manifest to {out_path}")
    if args.raw_out:
        raw_path = Path(args.raw_out)
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        with raw_path.open("w", encoding="utf-8") as fh:
            for r in results:
                fh.write(
                    json.dumps(
                        {
                            "ms": r.latency_ms,
                            "ttfb_ms": r.ttfb_ms,
                            "status": r.status,
                            "cache": r.cache,
                        }
                    )
                    + "\n"
                )

    print("\nMANIFEST " + json.dumps(manifest))


def main() -> None:
    asyncio.run(main_async())


if __name__ == "__main__":
    main()
