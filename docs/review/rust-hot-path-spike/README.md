# W5 step 1: Rust hot-path measurement spike

Measurement harness behind [`../rust-hot-path-spike.html`](../rust-hot-path-spike.html). Not
product code, not an operator tool. It runs only against its own throwaway compose
project (`w5measure`), never the shared local stack or a deployed one.

| File | What it does |
|---|---|
| `compose.yml` | The `w5measure` stack: Postgres, Redis, Qdrant, embedding, semantic cache, context compiler, API and gateway-rs, a mock provider and a bench container. Separate names, volumes and host ports (18xxx); every service pinned to its own CPUs; the API on one CPU. |
| `fast_mock_provider.py` | OpenAI-compatible mock (same answers as `tests/e2e/helpers/mock_openai_provider.py`) with keep-alive and one write per response, so provider time is ~0.2 ms seen from gateway-rs (0.67 ms p50 from the bench client, against 1.55 ms for the e2e helper, which opens a new connection per call). |
| `setup_workload.py` | Creates the workload through the public API as the development bootstrap admin: a key, a price, one pre-call guardrail, routes `bench-direct` and `bench-semantic`. `--delete` removes them. |
| `run_spike.py` | `scenarios` (end-to-end latency per scenario with `scripts/ops/bench/run_benchmark.py`, plus the probes), `hops` (tcpdump in the gateway's network namespace, tshark per-hop times), `saturation` (closed-loop concurrency sweep with cgroup CPU accounting). |
| `stream_end_probe.py` | Client-side end-of-stream stall: time from the `data: [DONE]` line to the end of the response, per streamed call. Run it in the bench container: from a Windows host Docker Desktop's port proxy hides the stall. |
| `provider_execute_probe.py` | Times the API's internal endpoints directly: preflight, and provider-execute (the python_adapter hop) plain and streamed, against the same mock. |
| `profile_preflight.py` | Runs inside the API container: the FastAPI app in process, exclusive wall-clock buckets (SQL, commit, Redis, guardrails, semantic cache, compiler, auth, request parse, response serialization, other) per endpoint, and a cProfile pass. |
| `results/` | Outputs used in the report (`raw/` has per-request latencies). `results/before-w5-d/` and `results/after-w5-d/` the W5-D one; `results/before-w5-0/` and `results/after-w5-0/` are the W5-0 re-measure (same-session baseline and the fixes), see the report's "After W5-0" section. `results/w5b-python/`, `results/w5b-rust/` and `results/w5b-rust-stream/` are the W5-B close-out (same stack with `W5_PREFIX=w5bmeasure W5_PORT_PREFIX=38`, the bench workspace switched with `PUT /gateway/engine {"engine": …, "force": true}`): before and after the decision-record fix. The `w5b-rust-stream` scenarios ran while the host was slowed (the mock baseline itself 2.6× slower); compare overhead over the baseline, and use its `quiet` saturation run. `results/w55-rust-cache/` (warm) and `results/w55-rust-cache-cold/` are the Wave 5.5 exact-cache run (`W5_PREFIX=w55measure W5_PORT_PREFIX=48`, rust engine); `W5_EMBEDDING_IMAGE` / `W5_SEMANTIC_IMAGE` swap in locally built optimization services. |

## Reproduce

```sh
docker build -f apps/api/Dockerfile -t w5measure/api:2eba85a .
docker build -t w5measure/gateway-rs:2eba85a apps/gateway-rs
docker pull nicolaka/netshoot

C="docker compose -p w5measure -f docs/review/rust-hot-path-spike/compose.yml"
$C create
# the embedding model, copied (read only) from an existing cache volume; or let it download
docker run --rm -v runledger_embedding_cache:/src:ro -v w5measure_embedding_cache:/dst python:3.13-slim cp -a /src/. /dst/
$C up -d
docker exec w5measure-bench python /repo/docs/review/rust-hot-path-spike/setup_workload.py --ctx /tmp/w5ctx.json

cd docs/review/rust-hot-path-spike
python run_spike.py scenarios --n 1000
W5_CAPTURE_DIR=/some/scratch/dir python run_spike.py hops --hop-n 300
python run_spike.py saturation --seconds 20 --levels 1,2,4,8,16,32
docker cp w5measure-bench:/tmp/w5ctx.json - | docker cp - w5measure-api:/tmp/
docker exec w5measure-api python -P /spike/profile_preflight.py --ctx /tmp/w5ctx.json --n 300 --out /spike/results/profile.json

$C down -v
```

### W5-0 re-measure

`--results` writes to another folder; `compare` prints overhead per scenario for several
folders (and the first-to-last-byte gap of streams from the raw files). Build the images
for each commit (tags `w5measure/api:<tag>`, `w5measure/gateway-rs:<tag>`), then per tag:

```sh
W5_SHA=<tag> $C up -d   # fresh stack, then setup_workload.py as above
python run_spike.py scenarios --n 1000 --results results/after-w5-0
docker exec w5measure-bench python -P /repo/docs/review/rust-hot-path-spike/stream_end_probe.py --ctx /tmp/w5ctx.json --n 300
python run_spike.py saturation --seconds 20 --levels 8 --results results/after-w5-0
python run_spike.py compare --compare results,results/before-w5-0,results/after-w5-0 --results results/after-w5-0
W5_SHA=<tag> $C down -v
```

### W5-D re-measure

The stack takes a few more variables (defaults are the W5-0 setup): `W5_PREFIX` (container
and image prefix, `run_spike.py` reads it too), `W5_PORT_PREFIX` (host ports, default `18`),
`W5_REDIS_AOF` / `W5_REDIS_POLICY` (W5-D needs `yes` / `volatile-lru`, or gateway-rs writes
synchronously) and `W5_WRITE_MODE` (`stream` | `sync`). The `writer` service runs the gateway
writer on CPUs 16–17 (it exits on images older than W5-D), and `saturation` counts its CPU
after waiting for the stream to drain. `saturation` also runs the bench client as several
processes (`--client-processes`, default one per 4 in flight, at most the bench container's
4 CPUs), counts the client's CPU and marks a level `CLIENT-BOUND` when the client used nearly
all of it: one Python client process saturates near 1,500 req/s, and sweeps before this change
measured the client at 16 and 32 in flight. W5-D ran as:

```sh
export W5_PREFIX=w5dmeasure W5_PORT_PREFIX=28
W5_SHA=base ...                                  # results/before-w5-d (master bf6a241)
W5_SHA=w5d W5_REDIS_AOF=yes W5_REDIS_POLICY=volatile-lru ...   # results/after-w5-d
python run_spike.py compare --compare results/after-w5-0,results/before-w5-d,results/after-w5-d --results results/after-w5-d
```

On Windows (Git Bash) export `MSYS_NO_PATHCONV=1` first. Bench scripts run with
`python -P`: with the bind-mounted repository first on `sys.path`, httpx's async client
pays ~10 ms a request in failed optional-import lookups on the Windows mount.
