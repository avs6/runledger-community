#!/usr/bin/env python3
"""Wave 5 step 1 measurement runs, driven from the host against the w5measure stack.

Every load runs inside the ``w5measure-bench`` container (compose network, no Docker
Desktop NAT hop) with scripts/ops/bench/run_benchmark.py. Results go to results/.

    python run_spike.py scenarios --n 1000     # end-to-end overhead per scenario
    python run_spike.py hops --n 300           # per-hop count and time (packet capture)
    python run_spike.py saturation --seconds 20
    python run_spike.py all

Needs: the stack up (compose.yml), setup_workload.py run with --ctx /tmp/w5ctx.json in
the bench container, and the nicolaka/netshoot image (tcpdump + tshark) for ``hops``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Container name prefix: the compose project's W5_PREFIX (W5-D ran as w5dmeasure next to W5-A).
PREFIX = os.environ.get("W5_PREFIX", "w5measure")
RESULTS = HERE / "results"  # --results changes it (W5-0 re-measure: results/after-w5-0)
SPIKE_IN_BENCH = "/repo/docs/review/rust-hot-path-spike"
BENCH = "/repo/scripts/ops/bench/run_benchmark.py"
ENV = {**os.environ, "MSYS_NO_PATHCONV": "1"}
# Scripts run with ``python -P``: the repository is bind-mounted from Windows, and with
# the script's directory first on sys.path every failed optional import httpx's async
# client makes per request stats that mount (~10 ms a request, measured).

# name -> run_benchmark.py arguments (alias, flags)
SCENARIOS: dict[str, list[str]] = {
    "exact_hit": ["--alias", "bench-direct", "--cache", "--warmup", "1", "--expect-cache", "exact"],
    "semantic_hit": [
        "--alias",
        "bench-semantic",
        "--cache",
        "--semantic-cache",
        "--unique-suffix",
        " ({i})",
        "--warmup",
        "1",
        "--expect-cache",
        "semantic",
    ],
    "direct_json": ["--alias", "bench-direct"],
    "direct_stream": ["--alias", "bench-direct", "--stream"],
    "headroom_token": ["--alias", "bench-direct", "--header", "X-RunLedger-Headroom: token"],
}
BASELINES: dict[str, list[str]] = {
    "mock_json": [],
    "mock_stream": ["--stream"],
}


def sh(cmd: list[str], *, check: bool = True, capture: bool = True) -> str:
    out = subprocess.run(cmd, env=ENV, check=check, capture_output=capture, text=True)
    return out.stdout if capture else ""


def bench(args: list[str]) -> dict:
    """Run run_benchmark.py in the bench container; return its manifest."""
    key = json.loads(sh(["docker", "exec", f"{PREFIX}-bench", "cat", "/tmp/w5ctx.json"]))["raw_key"]
    out = sh(["docker", "exec", f"{PREFIX}-bench", "python", "-P", BENCH, "--api-key", key, *args])
    line = next(ln for ln in out.splitlines() if ln.startswith("MANIFEST "))
    return json.loads(line[len("MANIFEST ") :])


def cgroup_usage_us(container: str) -> int:
    stat = sh(["docker", "exec", container, "cat", "/sys/fs/cgroup/cpu.stat"])
    return int(next(ln.split()[1] for ln in stat.splitlines() if ln.startswith("usage_usec")))


def save(name: str, data: dict | list) -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / name).write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"  wrote {(RESULTS / name).relative_to(HERE).as_posix()}")


# ── scenarios ──────────────────────────────────────────────────────────────────


def run_scenarios(n: int) -> None:
    out: dict[str, dict] = {}
    for name, extra in BASELINES.items():
        print(f"[baseline] {name}")
        out[name] = bench(
            [
                "--base-url",
                "http://mock:11990/v1",
                "--alias",
                "m",
                "--repeat",
                str(n),
                "--warmup",
                "20",
                *extra,
                "--raw-out",
                f"{SPIKE_IN_BENCH}/{RESULTS.relative_to(HERE).as_posix()}/raw/{name}.jsonl",
            ]
        )
    for name, extra in SCENARIOS.items():
        print(f"[scenario] {name}")
        warm = [] if "--warmup" in extra else ["--warmup", "20"]
        out[name] = bench(
            [
                "--base-url",
                "http://gateway:8210",
                "--repeat",
                str(n),
                *warm,
                *extra,
                "--raw-out",
                f"{SPIKE_IN_BENCH}/{RESULTS.relative_to(HERE).as_posix()}/raw/{name}.jsonl",
            ]
        )
        g = out[name]["gateway"]
        print(
            f"   ok {g['ok']}/{g['request_count']}  p50 {g['p50_latency_ms']}  p99 {g['p99_latency_ms']}  "
            f"cache {out[name]['cache_header_counts']}"
        )
    # The python_adapter hop, on the real endpoint (see provider_execute_probe.py).
    for mode, stream in (
        ("preflight", False),
        ("provider-execute", False),
        ("provider-execute", True),
        ("mock", False),
        ("mock", True),
    ):
        label = f"probe_{mode}{'_stream' if stream else ''}"
        print(f"[probe] {label}")
        res = sh(
            [
                "docker",
                "exec",
                f"{PREFIX}-bench",
                "python",
                "-P",
                f"{SPIKE_IN_BENCH}/provider_execute_probe.py",
                "--ctx",
                "/tmp/w5ctx.json",
                "--mode",
                mode,
                "--n",
                str(n),
                *(["--stream"] if stream else []),
            ]
        )
        out[label] = json.loads(res.strip().splitlines()[-1])
    save("scenarios.json", out)


# ── hops ───────────────────────────────────────────────────────────────────────

CAP_DIR = Path(os.environ.get("W5_CAPTURE_DIR", HERE / ".captures"))


def _capture_start(name: str) -> None:
    CAP_DIR.mkdir(parents=True, exist_ok=True)
    sh(["docker", "rm", "-f", f"{PREFIX}-cap"], check=False)
    sh(
        [
            "docker",
            "run",
            "-d",
            "--name",
            f"{PREFIX}-cap",
            "--net",
            f"container:{PREFIX}-gateway",
            "-v",
            f"{CAP_DIR.as_posix()}:/cap",
            "nicolaka/netshoot",
            "tcpdump",
            "-i",
            "eth0",
            "-s",
            "0",
            "-w",
            f"/cap/{name}.pcap",
            "tcp port 8000 or tcp port 11990 or tcp port 8210",
        ]
    )
    time.sleep(2)


def _capture_stop() -> None:
    time.sleep(1)
    sh(["docker", "stop", "-t", "2", f"{PREFIX}-cap"], check=False)
    sh(["docker", "rm", "-f", f"{PREFIX}-cap"], check=False)


def _tshark(name: str) -> list[tuple[str, int, float]]:
    """(uri path, server port, seconds from request to response headers) per HTTP exchange."""
    base = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{CAP_DIR.as_posix()}:/cap",
        "nicolaka/netshoot",
        "tshark",
        "-r",
        f"/cap/{name}.pcap",
        "-d",
        "tcp.port==8000,http",
        "-d",
        "tcp.port==11990,http",
        "-d",
        "tcp.port==8210,http",
        "-T",
        "fields",
    ]
    uris: dict[str, str] = {}
    for line in sh(
        [*base, "-Y", "http.request", "-e", "frame.number", "-e", "http.request.uri"]
    ).splitlines():
        parts = line.split("	")
        if len(parts) == 2:
            uris[parts[0]] = parts[1]
    rows = []
    out = sh(
        [
            *base,
            "-Y",
            "http.response",
            "-e",
            "http.request_in",
            "-e",
            "tcp.srcport",
            "-e",
            "http.time",
        ]
    )
    for line in out.splitlines():
        parts = line.split("	")
        if len(parts) == 3 and parts[2] and parts[0] in uris:
            rows.append((uris[parts[0]], int(parts[1].split(",")[0]), float(parts[2])))
    return rows


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return round(s[min(len(s) - 1, max(0, int(q * len(s) + 0.5) - 1))], 3)


HOP_NAMES = {
    "/gateway/runtime/internal/preflight": "preflight",
    "/gateway/runtime/internal/provider-execute": "provider-execute",
    "/gateway/runtime/internal/route-result": "route-result",
    "/gateway/runtime/internal/finalize": "finalize",
    "/gateway/runtime/internal/mirror": "mirror",
    "/gateway/runtime/events/signed": "events/signed",
}


def run_hops(n: int) -> None:
    out: dict[str, dict] = {}
    for name, extra in SCENARIOS.items():
        print(f"[hops] {name}")
        _capture_start(name)
        warm = [] if "--warmup" in extra else ["--warmup", "5"]
        manifest = bench(["--base-url", "http://gateway:8210", "--repeat", str(n), *warm, *extra])
        _capture_stop()
        rows = _tshark(name)
        client_requests = sum(1 for _, port, _ in rows if port == 8210)
        per: dict[str, dict] = {}
        for uri, port, secs in rows:
            if port == 8210:
                hop = "client→gateway (total)"
            elif port == 11990:
                hop = "provider (mock)"
            else:
                hop = HOP_NAMES.get(uri, uri)
            per.setdefault(hop, []).append(secs * 1000)
        out[name] = {
            "client_requests_seen": client_requests,
            "measured_requests": manifest["gateway"]["request_count"],
            "hops": {
                hop: {
                    "count": len(xs),
                    "per_request": round(len(xs) / client_requests, 3) if client_requests else None,
                    "p50_ms": _pct(xs, 0.5),
                    "p99_ms": _pct(xs, 0.99),
                    "mean_ms": round(statistics.fmean(xs), 3),
                }
                for hop, xs in sorted(per.items())
            },
        }
        for hop, d in out[name]["hops"].items():
            print(f"   {hop:<28} x{d['per_request']}  p50 {d['p50_ms']}  p99 {d['p99_ms']}")
    save("hops.json", out)


# ── saturation ─────────────────────────────────────────────────────────────────


def _writer_running() -> bool:
    return (
        sh(
            ["docker", "inspect", "-f", "{{.State.Running}}", f"{PREFIX}-writer"], check=False
        ).strip()
        == "true"
    )


def _wait_writes_drained(timeout_s: float = 120) -> None:
    """W5-D: wait until the gateway writer has recorded every queued write, so its CPU
    for the window's requests is all counted."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        info = sh(
            [
                "docker",
                "exec",
                f"{PREFIX}-redis",
                "redis-cli",
                "-a",
                "w5measure",
                "--no-auth-warning",
                "XINFO",
                "GROUPS",
                "rl:gateway:writes",
            ],
            check=False,
        ).split()
        fields = dict(zip(info[::2], info[1::2], strict=False))
        if not info or (fields.get("pending") == "0" and fields.get("lag") in ("0", None)):
            return
        time.sleep(0.5)


def client_processes(concurrency: int, setting: int) -> int:
    """Client processes for a level: one Python client saturates near 1,500 req/s and
    slows per request as concurrency grows, so by default one per 4 in flight, at most
    the bench container's 4 CPUs."""
    return setting if setting > 0 else max(1, min(4, math.ceil(concurrency / 4)))


def run_saturation(seconds: float, levels: list[int], label: str, processes: int = 0) -> None:
    out: dict[str, list] = {}
    # W5-D moved the finalize to the gateway writer (its own CPUs): count it too. The
    # bench client is counted so a run that measured the client is visible.
    parts = (
        "api",
        "gateway",
        "pg",
        "redis",
        "bench",
        *(("writer",) if _writer_running() else ()),
    )
    for name in ("exact_hit", "direct_json"):
        out[name] = []
        for c in levels:
            before = {k: cgroup_usage_us(f"{PREFIX}-{k}") for k in parts}
            manifest = bench(
                [
                    "--base-url",
                    "http://gateway:8210",
                    "--duration-seconds",
                    str(seconds),
                    "--concurrency",
                    str(c),
                    "--processes",
                    str(client_processes(c, processes)),
                    *SCENARIOS[name],
                    "--timeout-seconds",
                    "30",
                ]
            )
            if "writer" in parts:
                _wait_writes_drained()
            after = {k: cgroup_usage_us(f"{PREFIX}-{k}") for k in before}
            g = manifest["gateway"]
            # The CPU delta covers the docker exec around the timed window too, but the
            # containers are idle outside it, so divide by the timed window.
            cores = {k: round((after[k] - before[k]) / 1e6 / g["wall_seconds"], 3) for k in before}
            procs = manifest.get("processes", 1)
            # Each client process is one core at most: near that, the client was the limit.
            client_bound = cores["bench"] >= 0.85 * procs
            row = {
                "concurrency": c,
                "client_processes": procs,
                "client_bound": client_bound,
                "rps": g["throughput_rps"],
                "ok": g["ok"],
                "requests": g["request_count"],
                "status": manifest["status_counts"],
                "p50_ms": g["p50_latency_ms"],
                "p99_ms": g["p99_latency_ms"],
                "cpu_cores_used": cores,
                "timed_wall_s": g["wall_seconds"],
                "rps_per_api_core": round(g["throughput_rps"] / cores["api"], 1)
                if cores["api"]
                else None,
                "rps_per_api_and_writer_core": round(
                    g["throughput_rps"] / (cores["api"] + cores.get("writer", 0)), 1
                )
                if cores["api"]
                else None,
            }
            out[name].append(row)
            print(
                f"   {name} c={c:<3} rps {g['throughput_rps']:<8} p50 {g['p50_latency_ms']:<7} "
                f"p99 {g['p99_latency_ms']:<8} api cores {cores['api']}  gw {cores['gateway']}  "
                f"pg {cores['pg']}  writer {cores.get('writer', '-')}  "
                f"client {cores['bench']}/{procs}{' CLIENT-BOUND' if client_bound else ''}  "
                f"status {manifest['status_counts']}"
            )
    save(f"saturation_{label}.json", out)


# ── compare ────────────────────────────────────────────────────────────────────


def _overhead(folder: Path) -> dict[str, dict]:
    """Overhead per scenario (gateway minus the direct-mock baseline, quantile by
    quantile) and, for streams, the client-side gap between first and last byte (the
    mock answers in one write, so this is the end-of-stream stall plus ~0.1 ms)."""
    data = json.loads((folder / "scenarios.json").read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for name in SCENARIOS:
        if name not in data:
            continue
        g = data[name]["gateway"]
        base = data["mock_stream" if "--stream" in SCENARIOS[name] else "mock_json"]["gateway"]
        row = {
            "p50_ms": g["p50_latency_ms"],
            "p99_ms": g["p99_latency_ms"],
            "overhead_p50_ms": round(g["p50_latency_ms"] - base["p50_latency_ms"], 1),
            "overhead_p99_ms": round(g["p99_latency_ms"] - base["p99_latency_ms"], 1),
        }
        if "p50_ttfb_ms" in g:
            row["ttfb_p50_ms"] = g["p50_ttfb_ms"]
            raw = folder / "raw" / f"{name}.jsonl"
            if raw.exists():
                gaps = [
                    r["ms"] - r["ttfb_ms"]
                    for r in map(json.loads, raw.read_text(encoding="utf-8").splitlines())
                    if r.get("ttfb_ms") is not None
                ]
                row["end_gap_p50_ms"] = _pct(gaps, 0.5)
                row["end_gap_p99_ms"] = _pct(gaps, 0.99)
        out[name] = row
    return out


def run_compare(folders: list[str]) -> None:
    rows = {f: _overhead(HERE / f) for f in folders}
    print(json.dumps(rows, indent=2))
    save("compare.json", rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["scenarios", "hops", "saturation", "all", "compare"])
    ap.add_argument("--compare", default="results", help="compare: comma-separated result folders")
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--hop-n", type=int, default=300)
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--levels", default="1,2,4,8,16,32")
    ap.add_argument("--label", default="api1cpu")
    ap.add_argument(
        "--client-processes",
        type=int,
        default=0,
        help="saturation: bench client processes per level (0 = one per 4 in flight, max 4)",
    )
    ap.add_argument("--results", default="results", help="output folder, relative to this one")
    args = ap.parse_args()
    global RESULTS
    RESULTS = HERE / args.results
    (RESULTS / "raw").mkdir(parents=True, exist_ok=True)
    if args.what == "compare":
        run_compare(args.compare.split(","))
        return
    if args.what in ("scenarios", "all"):
        run_scenarios(args.n)
    if args.what in ("hops", "all"):
        run_hops(args.hop_n)
    if args.what in ("saturation", "all"):
        run_saturation(
            args.seconds,
            [int(x) for x in args.levels.split(",")],
            args.label,
            args.client_processes,
        )


if __name__ == "__main__":
    sys.exit(main())
