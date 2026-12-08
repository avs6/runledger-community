#!/usr/bin/env python3
"""Split the gateway control-plane endpoints' time into components (Wave 5 spike).

Runs inside the API container (same image, same pinned CPU), drives the real FastAPI
app in process over an ASGI transport against the stack's Postgres and Redis, with the
workload setup_workload.py created, and times every request with exclusive (nested
calls subtracted) wall-clock buckets:

  sql            SQLAlchemy cursor executes (statement round trips, asyncpg)
  commit         AsyncSession.commit minus the flush statements inside it (COMMIT + fsync)
  redis          redis.asyncio commands and pipelines (incl. Lua scripts)
  http_out       outbound httpx calls not covered below (semantic-cache store, ...)
  semantic_cache semantic_cache_svc.lookup incl. its HTTP call (embedding + Qdrant in the service)
  compiler       context_compiler.compile_messages incl. its HTTP call (Headroom in the service)
  guardrails     evaluate_guardrails, its own Python (regex and the rule interpreter)
  auth           _resolve_gateway_bearer_token, its own Python (key hash + lookups)
  request_parse  FastAPI dependency solving and request-body validation
  response_ser   FastAPI response-model validation + encoding, and JSON rendering
  handler        the endpoint's own Python not in a bucket above (decision logic, building
                 and reading ORM objects, SQLAlchemy statement compilation)
  framework      everything outside the endpoint: ASGI, middleware, route matching

Then a cProfile pass over the plain preflight for the top functions by own time.

    docker cp w5measure-bench:/tmp/w5ctx.json w5ctx.json && docker cp w5ctx.json w5measure-api:/tmp/
    docker exec w5measure-api python -P /spike/profile_preflight.py --ctx /tmp/w5ctx.json --n 300 \
        --out /spike/results/profile.json
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import io
import json
import logging
import pstats
import statistics
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ADMIN = {"X-Admin-Secret": "w5measure-admin-secret-0123456789abcdef"}
MESSAGES = [
    {"role": "user", "content": "Summarize what an AI FinOps control plane does in 3 bullets."}
]


class Buckets:
    """Exclusive wall-clock buckets: time spent in a nested bucket is not counted twice."""

    def __init__(self) -> None:
        self.stack: list[list[Any]] = []  # [name, started, child_time]
        self.totals: dict[str, float] = defaultdict(float)
        self.counts: dict[str, int] = defaultdict(int)

    def push(self, name: str) -> None:
        self.stack.append([name, time.perf_counter(), 0.0])

    def pop(self) -> None:
        name, started, child = self.stack.pop()
        elapsed = time.perf_counter() - started
        self.totals[name] += elapsed - child
        self.counts[name] += 1
        if self.stack:
            self.stack[-1][2] += elapsed

    def reset(self) -> None:
        self.stack.clear()
        self.totals.clear()
        self.counts.clear()


B = Buckets()


def wrap_async(owner: Any, attr: str, bucket: str) -> None:
    original = getattr(owner, attr)

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        B.push(bucket)
        try:
            return await original(*args, **kwargs)
        finally:
            B.pop()

    setattr(owner, attr, wrapper)


def wrap_sync(owner: Any, attr: str, bucket: str) -> None:
    original = getattr(owner, attr)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        B.push(bucket)
        try:
            return original(*args, **kwargs)
        finally:
            B.pop()

    setattr(owner, attr, wrapper)


def instrument() -> Any:
    import fastapi.routing as fr  # noqa: PLC0415
    import httpx  # noqa: PLC0415
    import redis.asyncio.client as rc  # noqa: PLC0415
    import starlette.responses as sr  # noqa: PLC0415
    from runledger_api.core.db import engine  # noqa: PLC0415
    from runledger_api.routers import gateway_runtime as gr  # noqa: PLC0415
    from sqlalchemy import event  # noqa: PLC0415
    from sqlalchemy.ext.asyncio import AsyncSession  # noqa: PLC0415

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _before(*_a: Any) -> None:
        B.push("sql")

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _after(*_a: Any) -> None:
        B.pop()

    @event.listens_for(engine.sync_engine, "handle_error")
    def _err(*_a: Any) -> None:
        if B.stack and B.stack[-1][0] == "sql":
            B.pop()

    wrap_async(AsyncSession, "commit", "commit")
    wrap_async(rc.Redis, "execute_command", "redis")
    wrap_async(rc.Pipeline, "execute", "redis")
    original_send = httpx.AsyncClient.send

    async def send(self: Any, *args: Any, **kwargs: Any) -> Any:
        # Not the profiler's own in-process client, and a service call made inside the
        # semantic-cache or compiler wrapper stays in that bucket.
        if isinstance(self._transport, httpx.ASGITransport) or (
            B.stack and B.stack[-1][0] in ("semantic_cache", "compiler")
        ):
            return await original_send(self, *args, **kwargs)
        B.push("http_out")
        try:
            return await original_send(self, *args, **kwargs)
        finally:
            B.pop()

    httpx.AsyncClient.send = send  # type: ignore[method-assign]
    wrap_async(gr.semantic_cache_svc, "lookup", "semantic_cache")
    wrap_async(gr.context_compiler, "compile_messages", "compiler")
    wrap_async(gr, "evaluate_guardrails", "guardrails")
    wrap_async(gr, "_resolve_gateway_bearer_token", "auth")
    wrap_async(fr, "run_endpoint_function", "handler")
    wrap_async(fr, "solve_dependencies", "request_parse")
    wrap_async(fr, "serialize_response", "response_ser")
    wrap_sync(sr.JSONResponse, "render", "response_ser")
    return engine


def preflight_body(
    ctx: dict, *, alias: str, cache: bool, semantic: bool = False, suffix: str = ""
) -> dict:
    msgs = [{"role": "user", "content": MESSAGES[0]["content"] + suffix}]
    return {
        "raw_key": ctx["raw_key"],
        "body": {
            "model": alias,
            "messages": msgs,
            "cache": cache,
            "semantic_cache": semantic,
            "metadata": {"workflow": "w5-bench"},
        },
        "client_ip": "172.18.0.10",
    }


def finalize_body(ctx: dict, pre: dict) -> dict:
    """What gateway-rs sends after a non-streamed provider call (main.rs, call_finalize)."""
    step = pre["execution_steps"][0]
    return {
        "workspace_id": pre["workspace_id"],
        "route_id": step["route_id"],
        "api_key_id": pre.get("api_key_id"),
        "model_requested": pre.get("model_requested"),
        "prepared_messages": pre["prepared_messages"],
        "response_json": {
            "id": "chatcmpl-x",
            "object": "chat.completion",
            "model": ctx["model"],
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "pong"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
        },
        "request_metadata": {"workflow": "w5-bench"},
        "request_tags": pre.get("request_tags", []),
        "latency_ms": 1,
        "total_wall_ms": 12,
        "decision_reason": step.get("decision_reason"),
        "cache": False,
        "semantic_cache_enabled": False,
        "guardrails_enabled": pre.get("guardrails_enabled", True),
        "compiler_enabled": False,
        "compiler_config": None,
        "ir_decision": None,
        "cache_key": pre.get("cache_key"),
        "semantic_scope": pre.get("semantic_scope"),
        "request_id": pre.get("request_id"),
        "decision": pre.get("decision"),
    }


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return round(s[min(len(s) - 1, max(0, int(q * len(s) + 0.5) - 1))], 3)


async def run(args: argparse.Namespace) -> dict:
    import httpx  # noqa: PLC0415
    from runledger_api.main import app  # noqa: PLC0415

    engine = instrument()
    engine.sync_engine.echo = False
    ctx = json.loads(Path(args.ctx).read_text())
    transport = httpx.ASGITransport(app=app)
    results: dict[str, Any] = {}
    async with httpx.AsyncClient(
        transport=transport, base_url="http://inproc", timeout=60
    ) as client:

        async def measure(
            name: str, make, n: int, headers: dict | None = None, path: str = "preflight"
        ) -> dict:
            per_req: list[float] = []
            per_bucket: dict[str, list[float]] = defaultdict(list)
            sql_counts: list[int] = []
            commit_counts: list[int] = []
            statuses: dict[int, int] = defaultdict(int)
            for i in range(args.warmup + n):
                body = make(i)
                B.reset()
                B.push("framework")
                t0 = time.perf_counter()
                resp = await client.post(
                    f"/gateway/runtime/internal/{path}",
                    headers={**ADMIN, **(headers or {})},
                    json=body,
                )
                elapsed = time.perf_counter() - t0
                B.pop()
                if i < args.warmup:
                    continue
                statuses[resp.status_code] += 1
                per_req.append(elapsed * 1000)
                sql_counts.append(B.counts.get("sql", 0))
                commit_counts.append(B.counts.get("commit", 0))
                for bucket, secs in B.totals.items():
                    per_bucket[bucket].append(secs * 1000)
            buckets = {}
            for bucket, xs in per_bucket.items():
                xs = xs + [0.0] * (n - len(xs))
                buckets[bucket] = {
                    "mean_ms": round(statistics.fmean(xs), 3),
                    "p50_ms": pct(xs, 0.5),
                    "share": None,
                }
            total_mean = statistics.fmean(per_req)
            for b in buckets.values():
                b["share"] = round(b["mean_ms"] / total_mean, 3)
            out = {
                "n": n,
                "statuses": dict(statuses),
                "p50_ms": pct(per_req, 0.5),
                "p99_ms": pct(per_req, 0.99),
                "mean_ms": round(total_mean, 3),
                "sql_statements_per_request": {
                    "min": min(sql_counts),
                    "max": max(sql_counts),
                    "mean": round(statistics.fmean(sql_counts), 2),
                },
                "commits_per_request": {"min": min(commit_counts), "max": max(commit_counts)},
                "buckets": dict(sorted(buckets.items(), key=lambda kv: -kv[1]["mean_ms"])),
            }
            print(
                f"\n[{name}] n={n} p50 {out['p50_ms']} p99 {out['p99_ms']} mean {out['mean_ms']} "
                f"sql {out['sql_statements_per_request']} commits {out['commits_per_request']} {dict(statuses)}"
            )
            for bucket, d in out["buckets"].items():
                print(f"   {bucket:<15} {d['mean_ms']:>8.3f} ms  {d['share'] * 100:5.1f}%")
            return out

        n = args.n
        results["preflight_miss"] = measure_res = await measure(
            "preflight, no cache (direct_json/stream path)",
            lambda i: preflight_body(ctx, alias="bench-direct", cache=False),
            n,
        )
        # A real preflight response to build finalize bodies from.
        pre = (
            await client.post(
                "/gateway/runtime/internal/preflight",
                headers=ADMIN,
                json=preflight_body(ctx, alias="bench-direct", cache=False),
            )
        ).json()
        results["finalize"] = await measure(
            "finalize (non-streamed)", lambda i: finalize_body(ctx, pre), n, path="finalize"
        )
        route_id = pre["execution_steps"][0]["route_id"]
        results["route_result"] = await measure(
            "route-result",
            lambda i: {"route_id": route_id, "success": True, "transient": False},
            n,
            path="route-result",
        )
        # Exact hit: store one entry through finalize (cache=true), then hit it. A fresh
        # suffix per run, so an entry stored by an earlier run doesn't skip the store.
        exact = f" [exact {time.time_ns()}]"
        warm = (
            await client.post(
                "/gateway/runtime/internal/preflight",
                headers=ADMIN,
                json=preflight_body(ctx, alias="bench-direct", cache=True, suffix=exact),
            )
        ).json()
        fb = finalize_body(ctx, warm)
        fb["cache"] = True
        await client.post("/gateway/runtime/internal/finalize", headers=ADMIN, json=fb)
        results["preflight_exact_hit"] = await measure(
            "preflight, exact-cache hit",
            lambda i: preflight_body(ctx, alias="bench-direct", cache=True, suffix=exact),
            n,
        )
        results["preflight_semantic_hit"] = await measure(
            "preflight, semantic-cache hit",
            lambda i: preflight_body(
                ctx, alias="bench-semantic", cache=True, semantic=True, suffix=f" ({i})"
            ),
            max(50, n // 3),
        )
        results["preflight_headroom_token"] = await measure(
            "preflight, X-RunLedger-Headroom: token",
            lambda i: {
                **preflight_body(ctx, alias="bench-direct", cache=False),
                "headroom_header": "token",
            },
            n,
        )
        _ = measure_res

        # cProfile: own time of the plain preflight, top functions.
        prof = cProfile.Profile()
        body = preflight_body(ctx, alias="bench-direct", cache=False)
        prof.enable()
        for _ in range(n):
            await client.post("/gateway/runtime/internal/preflight", headers=ADMIN, json=body)
        prof.disable()
        stream = io.StringIO()
        stats = pstats.Stats(prof, stream=stream).sort_stats("tottime")
        stats.print_stats(30)
        results["cprofile_preflight_top30_tottime"] = stream.getvalue()
        # Own time grouped by package (site-packages top-level name, or stdlib module), per request.
        groups: dict[str, float] = defaultdict(float)
        for (filename, _line, fn), (_cc, _nc, tt, _ct, _callers) in stats.stats.items():  # type: ignore[attr-defined]
            f = filename.replace("\\", "/")
            if "site-packages/" in f:
                key = f.split("site-packages/", 1)[1].split("/", 1)[0].removesuffix(".py")
            elif "/runledger_api/" in f:
                key = "runledger_api"
            elif f == "~":
                key = "builtins: " + fn.split(" ")[-1].strip("<>'")[:40]
            elif "/lib/python3" in f:
                key = "stdlib: " + f.split("/lib/python3", 1)[1].split("/", 1)[1].split("/", 1)[
                    0
                ].removesuffix(".py")
            else:
                key = "other: " + f[:40]
            groups[key] += tt
        results["cprofile_preflight_own_ms_per_request_by_package"] = {
            k: round(v * 1000 / n, 3) for k, v in sorted(groups.items(), key=lambda kv: -kv[1])
        }
        print("\ncProfile own time per preflight by package (ms):")
        for k, v in results["cprofile_preflight_own_ms_per_request_by_package"].items():
            print(f"   {k:<28} {v}")
    await engine.dispose()
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ctx", required=True)
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--warmup", type=int, default=20)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    logging.disable(logging.WARNING)
    results = asyncio.run(run(args))
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
