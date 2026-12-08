# Egress checks (headroom-ai 0.45.0)

Python-level: `egress_probe.py` installs an audit hook (socket.getaddrinfo / connect,
urllib, http.client, subprocess) and runs import -> Kompress warm -> two compress() calls.
Packet-level: `run_egress_docker.sh` runs the same probe in `w4spike/cc-hrk-egress` with
tcpdump on every interface; counts are TCP/UDP packets not to/from loopback.

| Run | Environment | Result |
|---|---|---|
| Windows venv, first run | HEADROOM_OFFLINE=1, HEADROOM_TELEMETRY=off, nothing pre-baked | 2 hosts contacted: `openaipublic.blob.core.windows.net` (tiktoken o200k_base BPE download, `headroom/tokenizers/tiktoken_counter.py:126`) and `huggingface.co` (huggingface_hub `_detect_agent._fetch_registry`, called when building HF headers because library mode does not set HF_HUB_OFFLINE) |
| Windows venv | + HF_HUB_OFFLINE=1, tiktoken cache pre-filled, fresh HF cache | 0 events; Kompress refuses to download ("HEADROOM_OFFLINE forbids fetching it"), compression falls back to the non-ML path |
| Windows venv | online, telemetry off, `warm_kompress_model(allow_download=True)` | downloads `chopratejas/kompress-v2-base` `onnx/kompress-int8-wo.onnx` (274,049,435 bytes, snapshot b1563631b35bfdcee37587ad530147497d820d4c) and `answerdotai/ModernBERT-base` `tokenizer.json` (2.1 MB, snapshot 8949b909ec900327062f0ebf497f51aef5e6f0c8); warm 8.2 s including download |
| A: container, image defaults | HEADROOM_OFFLINE=1, HF_HUB_OFFLINE=1, TRANSFORMERS_OFFLINE=1, HEADROOM_TELEMETRY=off, HEADROOM_BEACON=off, DO_NOT_TRACK=1; tiktoken + Kompress baked | **0 TCP/UDP packets, 0 DNS queries** (only ARP / IPv6 neighbour discovery from interface bring-up); Kompress warm 1.17 s; 0 Python-level events |
| B: container, all switches cleared | caches baked | 0 TCP/UDP packets: the library `compress()` path never starts the beacon (it is wired into the proxy, MCP server and framework integrations) |
| C: container, all switches cleared | caches not baked (empty TIKTOKEN_CACHE_DIR, HF agent registry removed) | 7,229 packets; DNS for `huggingface.co` and `openaipublic.blob.core.windows.net` (proves the capture sees traffic) |
| D: container, offline switches on | tiktoken cache not baked | 7,040 packets; DNS + HTTPS to `openaipublic.blob.core.windows.net`: **HEADROOM_OFFLINE does not cover tiktoken** |
| E: container, `--network none` | image defaults | works: Kompress warm 1.13 s, first compress 363 ms, second 24 ms, 20,612 -> 4,889 tokens |
| F: container, `--network none` | tiktoken not baked | tokenizer creation fails, falls back to estimation, compression still runs (fail-open) |
