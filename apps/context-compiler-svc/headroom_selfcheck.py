"""Headroom startup self-check for the Context Compiler image (W4-D).

Runs once in the server process before uvicorn starts (see ``serve.py``), so the Kompress
model is warm for the first request, and logs one JSON line with the offline state:

    {"event": "headroom_selfcheck", "ok": true, "offline_env": {...}, "kompress": "ready", ...}

It never stops the compiler from starting: the Headroom stage fails open, so a missing
model only means requests pass through uncompressed (with a reason in the decision trace).
Set ``HEADROOM_SELFCHECK_STRICT=1`` to exit non-zero instead, e.g. in CI or air-gapped
installs that must prove the bake. ``python headroom_selfcheck.py`` runs it standalone
(strict) and also compresses a small tool-output sample.

This module only checks the image. The stage itself (config, modes, recording) lives in
``app.py``.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any

logger = logging.getLogger("headroom.selfcheck")

# Every flag the spike needed for zero egress (docs/review/headroom-spike/results/egress.md).
# HEADROOM_OFFLINE alone is not enough: tiktoken downloads BPE files and huggingface_hub
# fetches an agent registry unless HF_HUB_OFFLINE is set too.
OFFLINE_ENV: dict[str, str] = {
    "HEADROOM_OFFLINE": "1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HEADROOM_TELEMETRY": "off",
    "HEADROOM_BEACON": "off",
    "DO_NOT_TRACK": "1",
}


def _sample_messages() -> list[dict[str, Any]]:
    rows = [
        {
            "id": i,
            "status": "ok" if i % 7 else "error",
            "region": "eu-west-1",
            "latency_ms": 40 + i % 13,
        }
        for i in range(120)
    ]
    return [
        {"role": "system", "content": "You are an operations assistant."},
        {"role": "user", "content": "Which request ids failed?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "list_requests", "arguments": "{}"},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": json.dumps(rows)},
    ]


def run(*, compress_sample: bool = False) -> dict[str, Any]:
    report: dict[str, Any] = {"event": "headroom_selfcheck", "ok": True}
    env = {k: os.environ.get(k) for k in OFFLINE_ENV}
    report["offline_env"] = env
    missing = [k for k, v in OFFLINE_ENV.items() if (env[k] or "").lower() != v]
    report["offline"] = not missing
    if missing:
        report["ok"] = False
        report["offline_missing"] = missing
    report["tiktoken_cache"] = os.environ.get("TIKTOKEN_CACHE_DIR")
    report["hf_home"] = os.environ.get("HF_HOME")

    try:
        from importlib.metadata import version

        import headroom  # noqa: F401

        report["headroom_version"] = version("headroom-ai")
    except Exception as exc:  # pragma: no cover - image without headroom
        report.update(ok=False, kompress="unavailable", error=f"import headroom: {exc}")
        return report

    if os.environ.get("HEADROOM_KOMPRESS", "1") == "0":
        # Lite image: Kompress was left out on purpose; Headroom runs without it.
        report["kompress"] = "not_installed"
    else:
        t0 = time.perf_counter()
        try:
            from headroom.transforms.kompress_compressor import warm_kompress_model

            # Never download at runtime: the model must come from the baked cache.
            ready = warm_kompress_model(allow_download=False)
            report["kompress"] = "ready" if ready else "unavailable"
            if not ready:
                report["ok"] = False
        except Exception as exc:
            report.update(ok=False, kompress="error", error=str(exc)[:300])
        report["kompress_warm_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    if compress_sample:
        t1 = time.perf_counter()
        try:
            from headroom import compress

            r = compress(_sample_messages(), model="gpt-4o")
            report["sample"] = {
                "tokens_before": r.tokens_before,
                "tokens_after": r.tokens_after,
                "ms": round((time.perf_counter() - t1) * 1000, 1),
            }
            if not r.tokens_after < r.tokens_before:
                report["ok"] = False
        except Exception as exc:
            report.update(ok=False, sample_error=str(exc)[:300])
    return report


def _strict() -> bool:
    return os.environ.get("HEADROOM_SELFCHECK_STRICT", "").lower() in {"1", "true", "yes"}


def startup() -> None:
    """Called by serve.py in the server process. Exits only in strict mode."""
    report = run()
    line = json.dumps(report, sort_keys=True)
    print(line, flush=True)
    if not report["ok"]:
        logger.warning("headroom self-check failed; the Headroom stage will fail open: %s", line)
        if _strict():
            sys.exit(1)


if __name__ == "__main__":
    out = run(compress_sample=True)
    print(json.dumps(out, sort_keys=True, indent=2))
    raise SystemExit(0 if out["ok"] else 1)
