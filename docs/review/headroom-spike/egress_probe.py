"""Egress probe for headroom-ai (W4 spike).

Installs a Python audit hook that records every DNS lookup, socket connect,
urllib request and subprocess spawn, then imports headroom and compresses a
mix of content types (JSON, logs, prose) so the Kompress path is exercised.
Prints a JSON report: what was attempted, and whether compression worked.

The audit hook only sees Python-level calls. Headroom's Rust core (_core) could
in principle open sockets natively, so the spike also runs this probe inside a
container with tcpdump capturing at the packet level and under
`--network none` (see run_egress_docker.sh).

Usage:  python egress_probe.py [--preload]
"""

from __future__ import annotations

import json
import os
import sys
import time

EVENTS: list[dict] = []
WATCH = {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "urllib.Request",
         "subprocess.Popen", "http.client.connect"}


def _hook(event: str, args: tuple) -> None:
    if event in WATCH:
        try:
            ev = {"event": event, "args": repr(args)[:200], "t": round(time.time(), 3)}
            if event in ("socket.getaddrinfo", "socket.connect") and os.environ.get("PROBE_STACKS"):
                import traceback
                ev["stack"] = [f"{f.filename.split('site-packages')[-1]}:{f.lineno} {f.name}"
                               for f in traceback.extract_stack()[:-1]
                               if any(k in f.filename for k in ("headroom", "tiktoken", "huggingface", "transformers"))][-6:]
            EVENTS.append(ev)
        except Exception:
            pass


sys.addaudithook(_hook)


def main() -> None:
    preload = "--preload" in sys.argv
    t0 = time.perf_counter()
    import headroom  # noqa: F401
    from headroom import compress

    import_ms = (time.perf_counter() - t0) * 1000
    rows = [{"id": i, "status": "ok" if i % 7 else "error", "latency_ms": 10 + i % 13,
             "host": f"web-{i % 4}", "msg": "request served" if i % 7 else "upstream timeout"}
            for i in range(300)]
    log = "\n".join(f"2026-12-01T10:{i // 60:02d}:{i % 60:02d}Z INFO worker-3 heartbeat ok seq={i}"
                    for i in range(400)) + "\n2026-12-01T10:07:00Z ERROR worker-3 disk full on /var/lib"
    prose = (" ".join(["The quarterly review covered pricing, routing and budget enforcement in detail."] * 60))
    messages = [
        {"role": "system", "content": "You are an SRE assistant."},
        {"role": "user", "content": "Check the service and tell me what failed."},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_metrics", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": json.dumps(rows)},
        {"role": "user", "content": "Also the logs:\n" + log},
        {"role": "user", "content": "And the notes:\n" + prose + "\nWhat failed?"},
    ]
    kompress_ready = None
    warm_ms = None
    if preload:
        try:
            from headroom.offline import is_offline
            from headroom.transforms.kompress_compressor import warm_kompress_model
            tw = time.perf_counter()
            kompress_ready = warm_kompress_model(allow_download=not is_offline())
            warm_ms = (time.perf_counter() - tw) * 1000
        except Exception as exc:  # pragma: no cover
            kompress_ready = f"error: {exc}"
    t1 = time.perf_counter()
    r = compress(messages, model="gpt-4o", compress_user_messages=True, protect_recent=0)
    first_ms = (time.perf_counter() - t1) * 1000
    t2 = time.perf_counter()
    r2 = compress(messages, model="gpt-4o", compress_user_messages=True, protect_recent=0)
    second_ms = (time.perf_counter() - t2) * 1000
    # Ignore loopback and AF_UNIX: nothing leaves the host through them.
    external = [e for e in EVENTS if e["event"] in ("socket.connect", "socket.getaddrinfo",
                                                     "urllib.Request", "http.client.connect")
                and "127.0.0.1" not in e["args"] and "localhost" not in e["args"]
                and "::1" not in e["args"]]
    print(json.dumps({
        "env": {k: os.environ.get(k) for k in ("HEADROOM_OFFLINE", "HEADROOM_TELEMETRY",
                                                "HEADROOM_BEACON", "HF_HUB_OFFLINE", "HF_HOME")},
        "headroom_version": getattr(sys.modules["headroom"], "__version__", "?"),
        "import_ms": round(import_ms, 1),
        "first_compress_ms": round(first_ms, 1),
        "second_compress_ms": round(second_ms, 1),
        "kompress_warm": kompress_ready,
        "kompress_warm_ms": None if warm_ms is None else round(warm_ms, 1),
        "tokens_before": r.tokens_before, "tokens_after": r.tokens_after,
        "tokens_after_2nd": r2.tokens_after,
        "transforms": r2.transforms_applied,
        "external_network_events": external,
        "subprocess_events": [e for e in EVENTS if e["event"] == "subprocess.Popen"],
        "all_event_count": len(EVENTS),
    }, indent=2))


if __name__ == "__main__":
    main()
