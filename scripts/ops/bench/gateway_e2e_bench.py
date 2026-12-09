#!/usr/bin/env python3
"""Gateway end-to-end overhead and throughput benchmark (CI job gateway-e2e-bench).

Runs against the throwaway stack in bench/ci/compose.yml (project ``rlbench``); every
request is sent from its bench container with run_benchmark.py, on the compose network:

  1. Workload through the public API, as the development bootstrap admin: a key, a price
     for the mock model, one pre-call guardrail and a route ``bench-<suffix>``.
  2. Baselines: the mock provider directly (plain and streamed).
  3. For each decision engine (python, then rust, switched per workspace with
     ``PUT /gateway/engine``): non-streamed, streamed and exact-cache-hit requests.
     Overhead = gateway percentile minus the mock's.
  4. Throughput: a closed loop of non-streamed requests per engine; requests per second
     per API core (and per API + gateway-writer core) from the containers' cgroup CPU.
  5. Checks the thresholds below, prints a Markdown table (appended to
     $GITHUB_STEP_SUMMARY in CI), writes JSON to --out and exits 1 on a breach.

    python scripts/ops/bench/gateway_e2e_bench.py --n 300 --out bench.json

Thresholds (overhead in ms, set from the Wave 5 targets with room for shared CI runners;
override with --max NAME=MS): see THRESHOLDS.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any

PREFIX = "rlbench"
BENCH = "/repo/scripts/ops/bench/run_benchmark.py"
ENV = {**os.environ, "MSYS_NO_PATHCONV": "1"}

# (engine, scenario, percentile) -> max overhead in ms. The Wave 5 targets on a pinned
# 32-thread host are: exact hit <= 5 ms p99, Rust-decided non-streamed <= 3 / 8 ms
# p50 / p99; a 4-CPU shared runner runs everything on the same cores, hence the room.
# Python's p99 on a shared runner is tail noise (127 ms in one run, p50 16 ms), so it is
# gated on p50 with a loose p99 that only catches a real regression.
THRESHOLDS: dict[str, float] = {
    "rust.exact_hit.p99": 15.0,
    "rust.direct_json.p50": 10.0,
    "rust.direct_json.p99": 30.0,
    "rust.direct_stream.p50": 10.0,
    "python.direct_json.p50": 40.0,
    "python.direct_json.p99": 250.0,
    "python.direct_stream.p50": 40.0,
    "python.exact_hit.p99": 60.0,
}

SCENARIOS: dict[str, list[str]] = {
    "direct_json": [],
    "direct_stream": ["--stream"],
    "exact_hit": ["--cache", "--expect-cache", "exact"],
}

# Runs inside the bench container: create or delete the workload, switch the engine.
SETUP = r"""
import json, sys, uuid, httpx
api = httpx.Client(base_url="http://api:8000", timeout=30)
tok = api.post("/auth/login", json={"email": "admin@runledger.local", "password": "runledger"})
tok.raise_for_status()
h = {"Authorization": "Bearer " + tok.json()["api_key"]}
cmd = sys.argv[1]
if cmd == "engine":
    r = api.put("/gateway/engine", headers=h, json={"engine": sys.argv[2], "force": True})
    r.raise_for_status(); print(json.dumps(r.json())); sys.exit()
if cmd == "create":
    s = uuid.uuid4().hex[:6]
    key = api.post("/settings/api-keys", headers=h, json={"name": "bench-" + s}); key.raise_for_status()
    price = api.post("/providers/pricing", headers=h, json={"provider": "ollama", "model": "bench-model", "input_cost_per_1m": 1, "output_cost_per_1m": 2}); price.raise_for_status()
    guard = api.post("/guardrails", headers=h, json={"name": "bench financial advice " + s, "mode": "pre_call", "rule_type": "builtin_filter", "template_id": "denied_financial_advice"}); guard.raise_for_status()
    route = api.post("/gateway/routes", headers=h, json={"alias": "bench-" + s, "provider": "ollama", "target_model": "bench-model"}); route.raise_for_status()
    print(json.dumps({"alias": "bench-" + s, "raw_key": key.json()["key"], "key_id": key.json()["id"], "pricing_id": price.json()["id"], "guardrail_id": guard.json()["id"], "route_id": route.json()["id"]}))
"""


def sh(cmd: list[str]) -> str:
    out = subprocess.run(cmd, env=ENV, check=True, capture_output=True, text=True)
    return out.stdout


def in_bench(*args: str) -> str:
    return sh(["docker", "exec", f"{PREFIX}-bench", "python", "-P", *args])


def bench(key: str, args: list[str]) -> dict[str, Any]:
    out = in_bench(BENCH, "--api-key", key, *args)
    line = next(ln for ln in out.splitlines() if ln.startswith("MANIFEST "))
    return json.loads(line[len("MANIFEST ") :])


def cpu_us(container: str) -> int:
    stat = sh(["docker", "exec", container, "cat", "/sys/fs/cgroup/cpu.stat"])
    return int(next(ln.split()[1] for ln in stat.splitlines() if ln.startswith("usage_usec")))


def drained(timeout_s: float = 120) -> None:
    """Wait until the gateway writer has recorded every queued write."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        info = sh(
            [
                "docker",
                "exec",
                f"{PREFIX}-redis",
                "redis-cli",
                "-a",
                "rlbench",
                "--no-auth-warning",
                "XINFO",
                "GROUPS",
                "rl:gateway:writes",
            ]
        ).split()
        fields = dict(zip(info[::2], info[1::2], strict=False))
        if not info or (fields.get("pending") == "0" and fields.get("lag") in ("0", None)):
            return
        time.sleep(0.5)


def pct(manifest: dict[str, Any], q: str) -> float:
    return float(manifest["gateway"][f"{q}_latency_ms"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=300, help="Requests per scenario")
    ap.add_argument("--seconds", type=float, default=10, help="Throughput window per engine")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--out", default=None, help="Write the results as JSON here")
    ap.add_argument("--max", action="append", default=[], help="Override a threshold: NAME=MS")
    args = ap.parse_args()
    limits = dict(THRESHOLDS)
    for item in args.max:
        name, _, ms = item.partition("=")
        if name not in limits:
            sys.exit(f"unknown threshold {name}; known: {', '.join(limits)}")
        limits[name] = float(ms)

    ctx = json.loads(in_bench("-c", SETUP, "create"))
    key, alias = ctx["raw_key"], ctx["alias"]
    results: dict[str, Any] = {"n": args.n, "baseline": {}, "engines": {}, "throughput": {}}

    for name, extra in (("json", []), ("stream", ["--stream"])):
        m = bench(
            key,
            ["--base-url", "http://mock:11990/v1", "--alias", "m", "--repeat", str(args.n)]
            + ["--warmup", "20", *extra],
        )
        results["baseline"][name] = {"p50": pct(m, "p50"), "p99": pct(m, "p99")}
        print(f"[baseline] mock {name}: p50 {pct(m, 'p50')} p99 {pct(m, 'p99')}")

    for engine in ("python", "rust"):
        in_bench("-c", SETUP, "engine", engine)
        time.sleep(2)  # the snapshot is republished and the gateway picks up the switch
        rows: dict[str, Any] = {}
        for name, extra in SCENARIOS.items():
            base = results["baseline"]["stream" if "--stream" in extra else "json"]
            if name == "exact_hit":
                # Store the answer first: the writer records it asynchronously.
                bench(
                    key,
                    ["--base-url", "http://gateway:8210", "--alias", alias]
                    + ["--repeat", "1", "--cache"],
                )
                drained()
                time.sleep(1)
            m = bench(
                key,
                ["--base-url", "http://gateway:8210", "--alias", alias]
                + ["--repeat", str(args.n), "--warmup", "20", *extra],
            )
            g = m["gateway"]
            rows[name] = {
                "ok": g["ok"],
                "requests": g["request_count"],
                "p50": pct(m, "p50"),
                "p99": pct(m, "p99"),
                "overhead_p50": round(pct(m, "p50") - base["p50"], 2),
                "overhead_p99": round(pct(m, "p99") - base["p99"], 2),
                "cache": m["cache_header_counts"],
                "status": m["status_counts"],
            }
            r = rows[name]
            print(
                f"[{engine}] {name}: ok {r['ok']}/{r['requests']} p50 {r['p50']} p99 {r['p99']} "
                f"overhead {r['overhead_p50']} / {r['overhead_p99']} cache {r['cache']}"
            )
        results["engines"][engine] = rows

        parts = ("api", "writer", "gateway")
        before = {p: cpu_us(f"{PREFIX}-{p}") for p in parts}
        m = bench(
            key,
            ["--base-url", "http://gateway:8210", "--alias", alias]
            + ["--duration-seconds", str(args.seconds), "--concurrency", str(args.concurrency)]
            + ["--processes", "2", "--timeout-seconds", "30"],
        )
        drained()
        after = {p: cpu_us(f"{PREFIX}-{p}") for p in parts}
        g = m["gateway"]
        cores = {p: (after[p] - before[p]) / 1e6 / g["wall_seconds"] for p in parts}
        results["throughput"][engine] = {
            "rps": g["throughput_rps"],
            "ok": g["ok"],
            "requests": g["request_count"],
            "cores": {p: round(c, 3) for p, c in cores.items()},
            "rps_per_api_core": round(g["throughput_rps"] / cores["api"], 1)
            if cores["api"] > 0.1
            else None,
            "rps_per_api_and_writer_core": round(
                g["throughput_rps"] / (cores["api"] + cores["writer"]), 1
            ),
        }
        t = results["throughput"][engine]
        print(
            f"[{engine}] throughput: {t['rps']} req/s, {t['rps_per_api_core']} per API core, "
            f"{t['rps_per_api_and_writer_core']} per API + writer core, cores {t['cores']}"
        )

    in_bench("-c", SETUP, "engine", "python")

    # Every request must succeed and every cache-hit request must be a hit.
    failures: list[str] = []
    for engine, rows in results["engines"].items():
        for name, r in rows.items():
            if r["ok"] != r["requests"]:
                failures.append(f"{engine}.{name}: {r['ok']}/{r['requests']} ok ({r['cache']})")
    for name, limit in limits.items():
        engine, scenario, q = name.split(".")
        value = results["engines"][engine][scenario][f"overhead_{q}"]
        if value > limit:
            failures.append(f"{name}: overhead {value} ms > {limit} ms")
    results["thresholds"] = limits
    results["failures"] = failures

    lines = [
        "### Gateway end-to-end overhead (ms over the mock provider)",
        "",
        "| Engine | Scenario | p50 | p99 | Overhead p50 | Overhead p99 | Limit |",
        "|---|---|---|---|---|---|---|",
    ]
    for engine, rows in results["engines"].items():
        for name, r in rows.items():
            lim = ", ".join(
                f"{k.rsplit('.', 1)[1]} ≤ {v:g}"
                for k, v in limits.items()
                if k.startswith(f"{engine}.{name}.")
            )
            lines.append(
                f"| {engine} | {name} | {r['p50']} | {r['p99']} | {r['overhead_p50']} "
                f"| {r['overhead_p99']} | {lim or '—'} |"
            )
    lines += [
        "",
        f"Mock baseline: json {results['baseline']['json']}, stream {results['baseline']['stream']}.",
        "",
        "| Engine | req/s | per API core | per API + writer core |",
        "|---|---|---|---|",
    ]
    for engine, t in results["throughput"].items():
        lines.append(
            f"| {engine} | {t['rps']} | {t['rps_per_api_core'] or '— (API idle)'} "
            f"| {t['rps_per_api_and_writer_core']} |"
        )
    lines += ["", "**Breaches:** " + ("; ".join(failures) if failures else "none")]
    table = "\n".join(lines)
    print("\n" + table)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(table + "\n")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
