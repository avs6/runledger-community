# W4 step 1: Headroom spike harness

Research harness behind [`../headroom-spike.html`](../headroom-spike.html). Not product code,
not an operator tool. Nothing here touches a running RunLedger stack.

| File | What it does |
|---|---|
| `generate_corpus.py` | Builds `corpus/corpus.json` (29 synthetic requests in five gateway traffic shapes, each with a question, needle strings and a reference answer). Filler prose is cached in `corpus/prose_cache.json` (written once by local Ollama `llama3.2:3b`), so regeneration is deterministic and needs no Ollama. |
| `methods.py` | The compared methods: the current Context Compiler (`apps/context-compiler-svc/app.py`, imported in process), the compiler plus the LLMLingua-2 stage, and seven Headroom configurations. |
| `bench.py` | `compress` (tokens with tiktoken o200k, latency), `answer` (Ollama reader), `judge` (needle check + LLM judges), `memory` (peak RSS per method in a fresh process), `report` (`results/summary.json`). |
| `checks.py` | OpenAI/Anthropic formats, prefix-cache stability over 8-turn sessions, fail-open on malformed input (each case in a child process with a 60 s timeout), CCR store contents. |
| `egress_probe.py`, `run_egress_docker.sh` | Python audit-hook and tcpdump egress checks. |
| `scale_probe.py` | Latency of one long single-line message by content kind. |
| `Dockerfile.spike` | `apps/context-compiler-svc` image + `headroom-ai==0.45.0` (+ onnxruntime, transformers and the baked Kompress model with `KOMPRESS=1`), offline env. |
| `results/` | Outputs used in the report. |

## Reproduce

```sh
# images (context: apps/context-compiler-svc)
docker build -t w4spike/cc-base apps/context-compiler-svc
docker build -f docs/review/headroom-spike/Dockerfile.spike --build-arg KOMPRESS=1 -t w4spike/cc-hrk apps/context-compiler-svc
docker build -f docs/review/headroom-spike/Dockerfile.spike --build-arg KOMPRESS=1 --build-arg TCPDUMP=1 -t w4spike/cc-hrk-egress apps/context-compiler-svc

cd docs/review/headroom-spike
python generate_corpus.py
# Headroom methods: Linux container, offline, 4 CPUs
docker run --rm --network none --cpus 4 -v "$PWD:/spike" -v "$WORK:/work" w4spike/cc-hrk \
  python /spike/bench.py compress --work /work/out --methods none,hr_default,hr_user,hr_nok,hr_noccr,hr_cache,hr_agent
# current compiler: host venv with fastapi + httpx + tiktoken; a local runledger-compression on :18209
#   (INTERNAL_SERVICE_TOKEN=spike) and Ollama with llama3.2:3b
python bench.py compress --work $WORK/out --methods rl_compiler,rl_compiler_llml --rl-reps 3
python bench.py answer --work $WORK/out                       # qwen3.5:9b, thinking off
python bench.py judge  --work $WORK/out                       # llama3.2:3b
python bench.py judge  --work $WORK/out --judge-model qwen3.5:9b --judge-key judge9b
python bench.py report --work $WORK/out
docker run --rm --network none --cpus 4 -v "$PWD:/spike" w4spike/cc-hrk python /spike/checks.py formats,cache,ccr /spike/results/checks.json
docker run --rm --network none --cpus 4 -v "$PWD:/spike" w4spike/cc-hrk python /spike/checks.py failopen /spike/results/checks-failopen.json
docker run --rm --cap-add NET_RAW --cap-add NET_ADMIN -v "$PWD:/spike:ro" w4spike/cc-hrk-egress sh /spike/run_egress_docker.sh
```

Run Headroom on Linux: on Windows it uses a pure-Python content detector (the native Magika
detector is off by default there), which routes content differently.
