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
| `provider_execute_probe.py` | Times the API's internal endpoints directly: preflight, and provider-execute (the python_adapter hop) plain and streamed, against the same mock. |
| `profile_preflight.py` | Runs inside the API container: the FastAPI app in process, exclusive wall-clock buckets (SQL, commit, Redis, guardrails, semantic cache, compiler, auth, request parse, response serialization, other) per endpoint, and a cProfile pass. |
| `results/` | Outputs used in the report (`raw/` has per-request latencies). |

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

On Windows (Git Bash) export `MSYS_NO_PATHCONV=1` first. Bench scripts run with
`python -P`: with the bind-mounted repository first on `sys.path`, httpx's async client
pays ~10 ms a request in failed optional-import lookups on the Windows mount.
