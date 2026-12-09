"""The Headroom compression stage of the Context Compiler (W4-A).

Headroom (``headroom-ai``, Apache-2.0, pinned) is imported as a library. The stage
compresses what goes into the model: JSON tool output, logs, search results,
diffs, HTML, tables and config structurally, and prose with the Kompress ONNX
model. It replaces the old ``tool_output`` and LLMLingua-2 ``compress`` stages.

Modes (``context_compiler_config.headroom.mode`` or ``X-RunLedger-Headroom``)
---------------------------------------------------------------------------
``cache`` (default)
    Per-session replay. The messages forwarded last turn are kept (encrypted, in
    Redis: see ``replay_store``); this turn resends that prefix byte for byte and
    compresses only what is new, so the provider's prompt cache keeps hitting.
    Without a session id (``metadata.session_id``) or a usable store it falls
    back to ``token`` mode and says why.
``token``
    Stateless: compress the whole request every turn. Deterministic, so the
    output is byte-stable across turns for the same input.
``agent``
    Lossless densification only (Headroom's ``mode="agent"``): no ML text
    compression, nothing removed, every message verified to round-trip.

Always
------
* CCR (``headroom_retrieve``) is off: the router is built with
  ``ccr_enabled=False`` and no retrieval markers, and each call runs with a
  per-request null CCR store, so nothing is written to Headroom's local SQLite.
* ``compress()`` runs in a bounded thread pool, never on the event loop, under a
  per-request deadline (``HEADROOM_DEADLINE_MS``, default 2000, well under the
  API's 5 s compiler timeout). A saturated pool skips instead of queueing.
* Input gate: a message holding a long run of one repeated character
  (``HEADROOM_MAX_CHAR_RUN``, default 2000) is protected from compression (the
  spike found such runs stall Headroom: 50 KB took 18 s), and a request over
  ``HEADROOM_MAX_INPUT_CHARS`` (default 4,000,000) is skipped.
* Fail open on every path: the outcome is ``applied``, ``skipped`` or
  ``failed_open`` with a reason, and the messages are never worse than the input
  (in cache mode the replayed prefix is still resent, which is what the provider
  already has cached).
* Verbosity steering (asks the model for shorter answers: it changes model
  behaviour, not just the prompt size) is off unless a route opts in.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from replay_store import ScopedEncryptedStore, StoreUnavailable

log = logging.getLogger("context_compiler.headroom")

# Nothing leaves the deployment: no telemetry, no beacon, no model or BPE downloads.
# HEADROOM_OFFLINE alone is not enough (the spike's egress probe): tiktoken and
# huggingface_hub have their own switches. Set before headroom is imported.
OFFLINE_ENV = {
    "HEADROOM_OFFLINE": "1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HEADROOM_TELEMETRY": "off",
    "HEADROOM_BEACON": "off",
    "DO_NOT_TRACK": "1",
    # Never open Headroom's local SQLite stores (CCR, result cache).
    "HEADROOM_STATELESS": "1",
}
for _k, _v in OFFLINE_ENV.items():
    os.environ.setdefault(_k, _v)

Mode = Literal["cache", "token", "agent"]
MODES: tuple[str, ...] = ("cache", "token", "agent")
OVERRIDES: tuple[str, ...] = ("off", *MODES)

#: Built-in Headroom compressors a route may select (``compressors``); each maps to
#: a ContentRouterConfig flag. ``None`` keeps Headroom's defaults. Kompress (prose)
#: is controlled by ``kompress``, not this list.
COMPRESSORS: dict[str, str] = {
    "smart_crusher": "enable_smart_crusher",  # JSON arrays / tool output
    "search": "enable_search_compressor",
    "log": "enable_log_compressor",
    "tabular": "enable_tabular_compressor",
    "config": "enable_config_compressor",
    "html": "enable_html_extractor",
    "code_aware": "enable_code_aware",
    "dense_line_elision": "enable_dense_line_elision",
    "image": "enable_image_optimizer",
}

DEADLINE_MS = int(os.getenv("HEADROOM_DEADLINE_MS", "2000"))
MAX_CHAR_RUN = int(os.getenv("HEADROOM_MAX_CHAR_RUN", "2000"))
MAX_INPUT_CHARS = int(os.getenv("HEADROOM_MAX_INPUT_CHARS", "4000000"))
WORKERS = max(1, int(os.getenv("HEADROOM_WORKERS", "2")))
MAX_INFLIGHT = max(WORKERS, int(os.getenv("HEADROOM_MAX_INFLIGHT", str(WORKERS * 2))))
VERBOSITY_LEVEL = 1  # Headroom's mildest level: "skip preamble and postamble"
DEFAULT_MODEL = "gpt-4o"  # tokenizer fallback when the route's model is unknown
# Context window Headroom plans against (it never drops messages to fit; this only
# scales its budget heuristics). The same default as headroom.compress().
MODEL_LIMIT = int(os.getenv("HEADROOM_MODEL_LIMIT", "200000"))


class HeadroomConfig(BaseModel):
    """``context_compiler_config.headroom`` (the W4 shared contract)."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    mode: Mode = "cache"
    kompress: bool = True
    compressors: list[str] | None = None
    protect_recent_turns: int = Field(default=2, ge=0, le=100)
    min_tokens: int = Field(default=500, ge=0)
    lossless_only: bool = False
    verbosity_steering: bool = False


# ── Helpers ───────────────────────────────────────────────────────────────────
_RUN_RE: re.Pattern[str] | None = None


def _run_re() -> re.Pattern[str]:
    global _RUN_RE
    if _RUN_RE is None:
        _RUN_RE = re.compile(r"(.)\1{" + str(max(1, MAX_CHAR_RUN - 1)) + ",}", re.DOTALL)
    return _RUN_RE


def _texts(node: Any) -> list[str]:
    """Every string inside a message's content (str, parts, tool_result blocks)."""
    out: list[str] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, str):
            out.append(cur)
        elif isinstance(cur, list):
            stack.extend(cur)
        elif isinstance(cur, dict):
            for key in ("content", "text", "input", "arguments"):
                if key in cur:
                    stack.append(cur[key])
    return out


def _message_chars(message: Any) -> int:
    return sum(
        len(t) for t in _texts(message.get("content") if isinstance(message, dict) else None)
    )


def gate(messages: list[dict[str, Any]]) -> tuple[set[int], str | None]:
    """(indices to protect, skip reason). Protects messages Headroom would stall on."""
    total = sum(_message_chars(m) for m in messages)
    if total > MAX_INPUT_CHARS:
        return set(), f"input_gate:too_large:{total}_chars"
    protect: set[int] = set()
    rx = _run_re()
    for i, m in enumerate(messages):
        content = m.get("content") if isinstance(m, dict) else None
        if any(len(t) >= MAX_CHAR_RUN and rx.search(t) for t in _texts(content)):
            protect.add(i)
    return protect, None


def message_hash(message: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            message, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
        ).encode("utf-8")
    ).hexdigest()


def _protect_recent_messages(messages: list[dict[str, Any]], turns: int) -> int:
    """How many trailing messages belong to the last ``turns`` turns (a turn starts at a
    user message). Passed to Headroom's ``protect_recent``: code in them stays verbatim."""
    if turns <= 0:
        return 0
    seen = 0
    for i in range(len(messages) - 1, -1, -1):
        if isinstance(messages[i], dict) and messages[i].get("role") == "user":
            seen += 1
            if seen == turns:
                return len(messages) - i
    return len(messages)


# ── Pipelines (CCR off) ───────────────────────────────────────────────────────
_pipelines: dict[tuple[Any, ...], Any] = {}
_pipelines_lock = threading.Lock()


def _pipeline(compressors: tuple[str, ...] | None, kompress: bool, lossless: bool) -> Any:
    key = (compressors, kompress, lossless)
    with _pipelines_lock:
        cached = _pipelines.get(key)
        if cached is not None:
            return cached
        from headroom.transforms import TransformPipeline  # noqa: PLC0415
        from headroom.transforms.content_router import (  # noqa: PLC0415
            ContentRouter,
            ContentRouterConfig,
        )

        flags: dict[str, Any] = {}
        if compressors is not None:
            flags = {flag: (name in compressors) for name, flag in COMPRESSORS.items()}
        router = ContentRouter(
            ContentRouterConfig(
                ccr_enabled=False,  # no headroom_retrieve, no originals kept
                ccr_inject_marker=False,  # no <<ccr:…>> markers in the forwarded text
                enable_kompress=kompress and not lossless,
                lossless=lossless,
                **flags,
            )
        )
        # ContentRouter only (no CacheAligner, which rewrites system prompts): the
        # configuration the spike measured as "Headroom, CCR off" (34% saved, 24/29).
        pipe = TransformPipeline(transforms=[router])
        _pipelines[key] = pipe
        return pipe


class _NullCCRStore:
    """Per-request CCR store that keeps nothing (belt and braces with ccr_enabled=False)."""

    def store(self, *args: Any, **kwargs: Any) -> str:
        return ""

    def retrieve(self, *args: Any, **kwargs: Any) -> None:
        return None

    def get(self, *args: Any, **kwargs: Any) -> None:
        return None

    def __getattr__(self, name: str) -> Any:
        return lambda *a, **k: None


_kompress_ready: bool | None = None


def kompress_available() -> bool:
    """True when the Kompress model loads from the baked cache (checked once).

    The lite image (``--build-arg HEADROOM_KOMPRESS=0``) leaves the model and its runtime
    out and sets ``HEADROOM_KOMPRESS=0``. Headroom then runs without Kompress, silently;
    the outcome says ``kompress_unavailable`` instead of claiming Kompress ran."""
    global _kompress_ready
    if _kompress_ready is None:
        if os.environ.get("HEADROOM_KOMPRESS", "1") == "0":
            _kompress_ready = False
        else:
            try:
                from headroom.transforms.kompress_compressor import (  # noqa: PLC0415
                    warm_kompress_model,
                )

                _kompress_ready = bool(warm_kompress_model(allow_download=False))
            except Exception:  # noqa: BLE001
                _kompress_ready = False
    return _kompress_ready


def tokens_estimated(pipe: Any, model: str) -> bool:
    """True when Headroom has no real tokenizer for ``model`` and counts ~4 chars/token.

    Llama models map to Meta's gated Hugging Face tokenizers, which the image can't bake
    (downloading needs an account that accepted the Llama licence) and the offline runtime
    can't fetch; Mistral needs mistral-common. Their token counts (and so tokens and
    dollars saved) are estimates, and the outcome says so (``tokens_estimated``)."""
    try:
        tok = pipe._get_tokenizer(model)
    except Exception:  # noqa: BLE001 — _count falls back to the estimate too
        return True
    tok = getattr(tok, "_counter", tok)  # headroom.tokenizer.Tokenizer wraps the counter
    if type(tok).__name__ == "EstimatingTokenCounter":
        return True
    fallback = getattr(tok, "_use_fallback", None)
    try:
        return bool(fallback()) if callable(fallback) else False
    except Exception:  # noqa: BLE001
        return True


def _count(pipe: Any, model: str, messages: list[dict[str, Any]]) -> int:
    try:
        return int(pipe._get_tokenizer(model).count_messages(messages))
    except Exception:  # noqa: BLE001
        return sum(max(1, _message_chars(m) // 4) for m in messages)


def _compress_sync(
    working: list[dict[str, Any]],
    *,
    mode: str,
    cfg: HeadroomConfig,
    model: str,
    frozen: int,
    protect: set[int],
) -> tuple[list[dict[str, Any]], list[str], bool | None]:
    """Run Headroom on ``working`` (thread-pool side). Returns (messages, transforms,
    lossless). Raises on failure; the caller fails open."""
    from headroom.cache.compression_store import (  # noqa: PLC0415
        clear_request_compression_store,
        set_request_compression_store,
    )

    protect_recent = _protect_recent_messages(working, cfg.protect_recent_turns)
    set_request_compression_store(_NullCCRStore())  # type: ignore[arg-type]
    try:
        if mode == "agent":
            from headroom import compress  # noqa: PLC0415
            from headroom.hooks import CompressionHooks  # noqa: PLC0415

            class _Protect(CompressionHooks):  # type: ignore[misc]
                def protect_messages(self, messages: Any, ctx: Any) -> set[int]:
                    return set(protect)

            res = compress(
                working,
                model=model,
                model_limit=MODEL_LIMIT,
                mode="agent",
                compress_user_messages=True,
                protect_recent=protect_recent,
                frozen_message_count=frozen,
                hooks=_Protect(),
            )
            transforms = list(res.transforms_applied or [])
            if res.tokens_before == 0 and not transforms and res.messages is working:
                raise RuntimeError("headroom_internal_error")
            return res.messages, transforms, res.lossless

        from headroom.utils import extract_user_query  # noqa: PLC0415

        compressors = tuple(sorted(cfg.compressors)) if cfg.compressors is not None else None
        pipe = _pipeline(compressors, cfg.kompress, cfg.lossless_only)
        result = pipe.apply(
            messages=working,
            model=model,
            model_limit=MODEL_LIMIT,
            context=extract_user_query(working),
            protect=set(protect),
            compress_user_messages=True,  # pasted logs/docs arrive as user turns
            protect_recent=protect_recent,
            frozen_message_count=frozen,
            kompress_model=None if (cfg.kompress and not cfg.lossless_only) else "disabled",
            record_metrics=False,
        )
        if result.tokens_after > result.tokens_before:  # inflation guard (as compress())
            return working, ["inflation_guard:reverted"], None
        return (
            result.messages,
            list(result.transforms_applied or []),
            (True if cfg.lossless_only else None),
        )
    finally:
        clear_request_compression_store()


_executor = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="headroom")
_inflight = 0
_inflight_lock = threading.Lock()


def _done(_: Any) -> None:
    global _inflight
    with _inflight_lock:
        _inflight -= 1


async def _run_with_deadline(fn: Any, deadline_ms: int) -> Any:
    """Run ``fn`` in the pool under a deadline. A timed-out call keeps its slot until
    it really ends, so a stalled input can't pile up threads (the pool reports busy)."""
    global _inflight
    with _inflight_lock:
        if _inflight >= MAX_INFLIGHT:
            raise _Busy()
        _inflight += 1
    future = _executor.submit(fn)
    future.add_done_callback(_done)
    return await asyncio.wait_for(asyncio.wrap_future(future), timeout=deadline_ms / 1000)


class _Busy(Exception):
    pass


def headroom_version() -> str | None:
    try:
        from importlib.metadata import version  # noqa: PLC0415

        return version("headroom-ai")
    except Exception:  # noqa: BLE001
        return None


def warm_up() -> dict[str, Any]:
    """Import Headroom, build the default pipeline and run one tiny compression, so the
    first real request doesn't pay for imports, tokenizers or the Kompress model."""
    info: dict[str, Any] = {"version": headroom_version(), "kompress": False}
    sample = [
        {"role": "user", "content": "warm up"},
        {
            "role": "tool",
            "tool_call_id": "w",
            "content": json.dumps([{"id": i, "ok": True} for i in range(64)]),
        },
    ]
    # Compression with kompress=True succeeds without the model (Headroom skips it), so
    # whether Kompress is there comes from loading the model, not from that run.
    info["kompress"] = kompress_available()
    for kompress in (False, True) if info["kompress"] else (False,):
        try:
            _compress_sync(
                sample,
                mode="token",
                cfg=HeadroomConfig(enabled=True, kompress=kompress),
                model=DEFAULT_MODEL,
                frozen=0,
                protect=set(),
            )
        except Exception:  # noqa: BLE001
            continue
    return info


# ── Session replay (cache mode) ───────────────────────────────────────────────
_store: ScopedEncryptedStore | None = None


def replay_store() -> ScopedEncryptedStore:
    global _store
    if _store is None:
        _store = ScopedEncryptedStore("headroom_replay")
    return _store


def set_replay_store(store: ScopedEncryptedStore | None) -> None:
    """Tests swap the store (fakeredis, a fixed key)."""
    global _store
    _store = store


def replayable_prefix(
    current: list[dict[str, Any]], state: Any
) -> tuple[int, list[dict[str, Any]]]:
    """(k, sent[:k]): the longest prefix of ``current`` that is unchanged since the
    last turn, and the exact messages forwarded for it then."""
    if not isinstance(state, dict):
        return 0, []
    hashes = state.get("orig")
    sent = state.get("sent")
    if not isinstance(hashes, list) or not isinstance(sent, list) or len(hashes) != len(sent):
        return 0, []
    k = 0
    for i, m in enumerate(current):
        if i >= len(hashes) or hashes[i] != message_hash(m):
            break
        k += 1
    return k, list(sent[:k])


# ── The stage ─────────────────────────────────────────────────────────────────
def _outcome(status: str, reason: str | None, mode: str | None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "status": status,
        "reason": reason,
        "mode": mode,
        "tokens_before": 0,
        "tokens_after": 0,
        "tokens_saved": 0,
    }
    out.update(extra)
    return out


def _apply_steering(messages: list[dict[str, Any]]) -> bool:
    try:
        from headroom.proxy.output_steering import (  # noqa: PLC0415
            apply_openai_chat_verbosity_steering,
        )

        return bool(apply_openai_chat_verbosity_steering({"messages": messages}, VERBOSITY_LEVEL))
    except Exception:  # noqa: BLE001
        return False


async def run_headroom(
    messages: list[dict[str, Any]],
    cfg: HeadroomConfig,
    *,
    workspace: str | None,
    session_id: str | None,
    model: str | None,
    override: str | None = None,
    deadline_ms: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compress ``messages`` with Headroom. Never raises; returns (messages, outcome)."""
    started = time.perf_counter()
    try:
        out_messages, outcome = await _run(
            messages,
            cfg,
            workspace=workspace,
            session_id=session_id,
            model=model or DEFAULT_MODEL,
            override=override,
            deadline_ms=deadline_ms if deadline_ms is not None else DEADLINE_MS,
        )
    except Exception as exc:  # noqa: BLE001 — fail open, whatever happened
        log.warning("headroom_failed_open error=%s", type(exc).__name__)
        out_messages, outcome = (
            messages,
            _outcome("failed_open", f"error:{type(exc).__name__}", cfg.mode),
        )
    outcome["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return out_messages, outcome


async def _run(
    messages: list[dict[str, Any]],
    cfg: HeadroomConfig,
    *,
    workspace: str | None,
    session_id: str | None,
    model: str,
    override: str | None,
    deadline_ms: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    override = (override or "").strip().lower() or None
    if override == "off":
        return messages, _outcome("skipped", "request_override:off", None)
    if override in MODES:
        cfg = cfg.model_copy(update={"mode": override, "enabled": True})
    if not cfg.enabled:
        return messages, _outcome("skipped", "disabled", None)
    if cfg.compressors is not None:
        unknown = sorted(set(cfg.compressors) - set(COMPRESSORS))
        if unknown:
            return messages, _outcome(
                "skipped", f"unknown_compressors:{','.join(unknown)}", cfg.mode
            )
    if not messages:
        return messages, _outcome("skipped", "no_messages", cfg.mode)

    requested = cfg.mode
    mode: str = requested
    reasons: list[str] = []
    if override in MODES:
        reasons.append(f"request_override:{override}")

    # Cache mode needs a session and the store; otherwise token mode, with the reason.
    state: Any = None
    store = replay_store()
    if mode == "cache":
        if not workspace or not session_id:
            mode = "token"
            reasons.append("cache_fallback:no_session_id")
        else:
            try:
                state = await store.get(workspace, session_id)
            except StoreUnavailable as exc:
                mode = "token"
                reasons.append(f"cache_fallback:store_unavailable:{exc}")

    k, prefix = replayable_prefix(messages, state) if mode == "cache" else (0, [])
    working = prefix + messages[k:]

    async def _save(final: list[dict[str, Any]]) -> None:
        if mode != "cache" or not workspace or not session_id:
            return
        try:
            stored = await store.put(
                workspace,
                session_id,
                {"orig": [message_hash(m) for m in messages], "sent": final},
            )
            if not stored:
                reasons.append("replay_state_too_large")
        except StoreUnavailable as exc:
            reasons.append(f"replay_save_failed:{exc}")

    def _finish(
        status: str, reason: str | None, final: list[dict[str, Any]], pipe: Any, **extra: Any
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        before = _count(pipe, model, messages)
        after = _count(pipe, model, final) if final is not messages else before
        if pipe is not None and tokens_estimated(pipe, model):
            reasons.append("tokens_estimated")
        wants_kompress = bool(cfg.kompress and mode != "agent" and not cfg.lossless_only)
        if wants_kompress and status == "applied" and not kompress_available():
            reasons.append("kompress_unavailable")
            wants_kompress = False
        all_reasons = [r for r in [reason, *reasons] if r]
        return final, _outcome(
            status,
            "; ".join(all_reasons) or None,
            mode,
            requested_mode=requested,
            tokens_before=before,
            tokens_after=after,
            tokens_saved=max(0, before - after),
            replayed_messages=k,
            kompress=wants_kompress,
            **extra,
        )

    count_pipe = _pipeline(None, False, False)
    protect, gate_reason = gate(working)
    if gate_reason:
        # Too large to compress at all: resend the replayed prefix, nothing else changes.
        await _save(working)
        return _finish("skipped", gate_reason, working, count_pipe)
    if protect:
        reasons.append(f"input_gate:protected_{len(protect)}_message(s)_long_char_run")

    if _count(count_pipe, model, messages) < cfg.min_tokens:
        await _save(working)
        return _finish("skipped", f"below_min_tokens:{cfg.min_tokens}", working, count_pipe)

    try:
        compressed, transforms, lossless = await _run_with_deadline(
            lambda: _compress_sync(
                working, mode=mode, cfg=cfg, model=model, frozen=k, protect=protect
            ),
            deadline_ms,
        )
    except TimeoutError:
        await _save(working)
        return _finish("failed_open", f"deadline_exceeded:{deadline_ms}ms", working, count_pipe)
    except asyncio.TimeoutError:  # noqa: UP041 — distinct class before Python 3.11
        await _save(working)
        return _finish("failed_open", f"deadline_exceeded:{deadline_ms}ms", working, count_pipe)
    except _Busy:
        await _save(working)
        return _finish("skipped", "busy:compression_pool_full", working, count_pipe)
    except Exception as exc:  # noqa: BLE001
        log.warning("headroom_compress_failed error=%s", type(exc).__name__)
        await _save(working)
        return _finish("failed_open", f"error:{type(exc).__name__}", working, count_pipe)

    if not isinstance(compressed, list) or len(compressed) != len(working):
        await _save(working)
        return _finish("failed_open", "shape_changed", working, count_pipe)
    # The replayed prefix is resent byte for byte even if a transform drifted on it.
    final = prefix + list(compressed[k:])

    steered = False
    if cfg.verbosity_steering:
        steered = _apply_steering(final)
        if steered:
            reasons.append("verbosity_steering:on (changes model behaviour)")

    await _save(final)
    final_tokens = _count(count_pipe, model, final)
    status = (
        "applied" if final_tokens < _count(count_pipe, model, messages) or steered else "skipped"
    )
    return _finish(
        status,
        None if status == "applied" else "nothing_to_compress",
        final,
        count_pipe,
        transforms=transforms[:20],
        lossless=lossless,
        verbosity_steering=steered,
    )
