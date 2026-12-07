"""Compression methods compared in the W4 spike.

Each method takes an OpenAI-format request {"messages", "tools"} and returns
the messages to forward plus a short note. Methods are created lazily so a
process only loads what it runs (this matters for the memory measurement).

  none              forward unchanged (quality ceiling, 0 savings)
  rl_compiler       current Context Compiler, default config (dedup, tool_output, rerank,
                    compaction; compress off). tool_output and compaction call a local LLM.
  rl_compiler_llml  the same plus the opt-in LLMLingua-2 stage (runledger-compression,
                    rate 0.5, compress_when=always): the existing prompt-compression service
  hr_default        headroom.compress() library defaults: Kompress on, CCR markers on,
                    user messages skipped, protect_recent=4
  hr_user           as hr_default, plus compress_user_messages=True (pasted logs/docs
                    arrive as user turns in gateway traffic)
  hr_nok            as hr_user, Kompress disabled (structural compressors only)
  hr_noccr          as hr_user, CCR off: lossy compressors run, but no retrieval markers
                    (what W4-B "ship without CCR first" would forward)
  hr_cache          as hr_user, in cache mode: every turn before the newest user turn is
                    frozen (what HEADROOM_MODE=cache does per request, without the proxy's
                    per-session replay store)
  hr_agent          mode="agent": lossless densification only, verified round-trip

Environment for rl_*: RERANKER_SVC_URL points at a closed port (rerank fails open; it
only engages above token_budget=32000 anyway), OLLAMA_BASE_URL=local Ollama with
COMPILER_LLM_MODEL=llama3.2:3b, COMPRESSION_SVC_URL=a local runledger-compression.
"""

from __future__ import annotations

import asyncio
import copy
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any, Callable

REPO = Path(os.environ.get("RL_REPO") or Path(__file__).resolve().parents[min(3, len(Path(__file__).resolve().parents) - 1)])
HR_MODEL = "gpt-4o"

METHODS = ["none", "rl_compiler", "rl_compiler_llml", "hr_default", "hr_user", "hr_nok",
           "hr_noccr", "hr_cache", "hr_agent"]


def _load_compiler():
    os.environ.setdefault("RERANKER_SVC_URL", "http://127.0.0.1:9")
    os.environ.setdefault("OLLAMA_BASE_URL", "http://localhost:11434/v1")
    os.environ.setdefault("COMPILER_LLM_MODEL", "llama3.2:3b")
    os.environ.setdefault("COMPRESSION_SVC_URL", "http://127.0.0.1:18209")
    os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "spike")
    os.environ.setdefault("COMPILER_TIMEOUT_SECONDS", "60")
    spec = importlib.util.spec_from_file_location(
        "cc_app", REPO / "apps" / "context-compiler-svc" / "app.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cc_app"] = mod  # pydantic resolves the postponed annotations through it
    spec.loader.exec_module(mod)
    return mod


def _rl(llml: bool) -> Callable:
    mod = _load_compiler()
    loop = asyncio.new_event_loop()

    def run(req: dict) -> tuple[list[dict], dict]:
        cfg: dict[str, Any] = {}
        if llml:
            cfg = {"stages": {"dedup": True, "tool_output": True, "rerank": True, "compaction": True,
                              "compress": True},
                   "compress_when": "always", "compression_rate": 0.5}
        creq = mod.CompileRequest(messages=copy.deepcopy(req["messages"]), tools=req.get("tools"),
                                  config=mod.CompileConfig(**cfg))
        resp = loop.run_until_complete(mod.compile_context(creq))
        return resp.messages, {"report": resp.token_report, "dropped": resp.dropped,
                               "degraded": resp.degraded}
    return run


def _hr(**kw) -> Callable:
    from headroom import compress

    def run(req: dict) -> tuple[list[dict], dict]:
        r = compress(copy.deepcopy(req["messages"]), model=HR_MODEL, **kw)
        return r.messages, {"transforms": r.transforms_applied, "lossless": r.lossless,
                            "hr_before": r.tokens_before, "hr_after": r.tokens_after}
    return run


def _hr_cache() -> Callable:
    from headroom import compress

    def run(req: dict) -> tuple[list[dict], dict]:
        msgs = req["messages"]
        frozen = len(msgs) - 1 if msgs and msgs[-1].get("role") == "user" else len(msgs)
        r = compress(copy.deepcopy(msgs), model=HR_MODEL, compress_user_messages=True,
                     frozen_message_count=frozen)
        return r.messages, {"transforms": r.transforms_applied, "frozen": frozen}
    return run


def _hr_noccr() -> Callable:
    import headroom.compress  # noqa: F401  (the package re-exports a function of the same name)
    from headroom.transforms import TransformPipeline
    from headroom.transforms.content_router import ContentRouter, ContentRouterConfig

    pipe = TransformPipeline(transforms=[ContentRouter(ContentRouterConfig(
        ccr_enabled=False, ccr_inject_marker=False, enable_kompress=True))])
    hc = sys.modules["headroom.compress"]

    def run(req: dict) -> tuple[list[dict], dict]:
        saved = hc._pipeline
        hc._pipeline = pipe  # compress() uses this singleton for the default regime
        try:
            r = hc.compress(copy.deepcopy(req["messages"]), model=HR_MODEL, compress_user_messages=True)
        finally:
            hc._pipeline = saved
        return r.messages, {"transforms": r.transforms_applied}
    return run


def warm_kompress() -> bool:
    from headroom.offline import is_offline
    from headroom.transforms.kompress_compressor import warm_kompress_model
    return warm_kompress_model(allow_download=not is_offline())


def make(name: str) -> Callable:
    if name == "none":
        return lambda req: (req["messages"], {})
    if name == "rl_compiler":
        return _rl(False)
    if name == "rl_compiler_llml":
        return _rl(True)
    if name == "hr_default":
        return _hr()
    if name == "hr_user":
        return _hr(compress_user_messages=True)
    if name == "hr_nok":
        return _hr(compress_user_messages=True, kompress_model="disabled")
    if name == "hr_noccr":
        return _hr_noccr()
    if name == "hr_cache":
        return _hr_cache()
    if name == "hr_agent":
        return _hr(mode="agent", compress_user_messages=True)
    raise ValueError(name)
