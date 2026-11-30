"""
Anthropic client instrumentation.

Monkey-patches ``anthropic.Anthropic`` and ``anthropic.AsyncAnthropic`` so that every
``messages.create`` call is automatically captured as a ``provider_call`` event with
surrounding ``run_start``/``run_end`` and ``span_start``/``span_end`` pairs.

Usage::

    from runledger_sdk import RunLedger
    rl = RunLedger(api_key="rl_live_...")
    rl.instrument()          # patches OpenAI
    rl.instrument_anthropic()  # patches Anthropic

    import anthropic
    client = anthropic.Anthropic()
    # All subsequent messages.create calls are tracked automatically.
"""

from __future__ import annotations

import time
import uuid as _uuid_mod
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import structlog

from runledger_sdk._stream import (
    Finish,
    Observe,
    StreamOutcome,
    instrument_async_stream,
    instrument_sync_stream,
)
from runledger_sdk.context import get_context_snapshot, get_run_id
from runledger_sdk.openai import _safe_serialize, _sync_budget_check

if TYPE_CHECKING:
    from runledger_sdk.transport import SyncTransport

log = structlog.get_logger()

_patched = False


def instrument_anthropic(transport: SyncTransport) -> None:
    """
    Monkey-patch ``anthropic.resources.messages.Messages`` and
    ``anthropic.resources.messages.AsyncMessages``.

    Safe to call multiple times — subsequent calls are no-ops.
    """
    global _patched
    if _patched:
        return

    try:
        import anthropic  # noqa: PLC0415
    except ImportError as exc:
        raise ImportError(
            "anthropic package is required for Anthropic instrumentation. "
            "Install it with: pip install anthropic"
        ) from exc

    _patch_sync(anthropic, transport)
    _patch_async(anthropic, transport)
    _patched = True
    log.info("runledger_anthropic_instrumented")


def uninstrument_anthropic() -> None:
    """Undo the monkey-patch. Primarily useful for testing."""
    global _patched
    if not _patched:
        return
    try:
        import anthropic  # noqa: PLC0415

        messages_cls = anthropic.resources.messages.Messages
        async_messages_cls = anthropic.resources.messages.AsyncMessages

        if hasattr(messages_cls, "_rl_original_create"):
            messages_cls.create = messages_cls._rl_original_create
            del messages_cls._rl_original_create

        if hasattr(async_messages_cls, "_rl_original_create"):
            async_messages_cls.create = async_messages_cls._rl_original_create
            del async_messages_cls._rl_original_create

    except ImportError:
        pass
    _patched = False


# ── Sync patch ─────────────────────────────────────────────────────────────────


def _patch_sync(anthropic: Any, transport: SyncTransport) -> None:
    messages_cls = anthropic.resources.messages.Messages
    original = messages_cls.create
    messages_cls._rl_original_create = original  # noqa: SLF001

    def patched_create(self: Any, *args: Any, **kwargs: Any) -> Any:
        run_id = get_run_id()
        ctx = get_context_snapshot()
        model = kwargs.get("model", "unknown")
        span_id = str(_uuid_mod.uuid4())
        messages = _build_messages_payload(kwargs)
        started_at = datetime.now(UTC)
        t0 = time.perf_counter()

        if transport.budget_check and not transport._local:
            _sync_budget_check(transport, ctx, kwargs)

        transport.enqueue(_build_run_start(run_id, ctx, started_at))
        transport.enqueue(_build_span_start(run_id, span_id, model, started_at))

        try:
            result = original(self, *args, **kwargs)
            # stream=True: record when the stream ends, errors or is closed.
            if kwargs.get("stream") and instrument_sync_stream(
                result, *_stream_hooks(transport, run_id, span_id, model, messages, t0)
            ):
                return result
            latency_ms = int((time.perf_counter() - t0) * 1000)
            transport.enqueue(
                _build_span_end(run_id, span_id, "succeeded", messages, result)
            )
            transport.enqueue(
                _build_provider_call(run_id, span_id, model, result, latency_ms)
            )
            transport.enqueue(_build_run_end(run_id, "succeeded", result))
            return result
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            transport.enqueue(
                _build_span_end(run_id, span_id, "failed", messages, None)
            )
            transport.enqueue(
                _build_provider_call_error(run_id, span_id, model, exc, latency_ms)
            )
            transport.enqueue(_build_run_end(run_id, "failed", None))
            raise

    messages_cls.create = patched_create


# ── Async patch ────────────────────────────────────────────────────────────────


def _patch_async(anthropic: Any, transport: SyncTransport) -> None:
    async_messages_cls = anthropic.resources.messages.AsyncMessages
    original_async = async_messages_cls.create
    async_messages_cls._rl_original_create = original_async  # noqa: SLF001

    async def patched_async_create(self: Any, *args: Any, **kwargs: Any) -> Any:
        run_id = get_run_id()
        ctx = get_context_snapshot()
        model = kwargs.get("model", "unknown")
        span_id = str(_uuid_mod.uuid4())
        messages = _build_messages_payload(kwargs)
        started_at = datetime.now(UTC)
        t0 = time.perf_counter()

        if transport.budget_check and not transport._local:
            _sync_budget_check(transport, ctx, kwargs)

        transport.enqueue(_build_run_start(run_id, ctx, started_at))
        transport.enqueue(_build_span_start(run_id, span_id, model, started_at))

        try:
            result = await original_async(self, *args, **kwargs)
            # stream=True: record when the stream ends, errors or is closed.
            if kwargs.get("stream") and instrument_async_stream(
                result, *_stream_hooks(transport, run_id, span_id, model, messages, t0)
            ):
                return result
            latency_ms = int((time.perf_counter() - t0) * 1000)
            transport.enqueue(
                _build_span_end(run_id, span_id, "succeeded", messages, result)
            )
            transport.enqueue(
                _build_provider_call(run_id, span_id, model, result, latency_ms)
            )
            transport.enqueue(_build_run_end(run_id, "succeeded", result))
            return result
        except Exception as exc:
            latency_ms = int((time.perf_counter() - t0) * 1000)
            transport.enqueue(
                _build_span_end(run_id, span_id, "failed", messages, None)
            )
            transport.enqueue(
                _build_provider_call_error(run_id, span_id, model, exc, latency_ms)
            )
            transport.enqueue(_build_run_end(run_id, "failed", None))
            raise

    async_messages_cls.create = patched_async_create


# ── Streaming ─────────────────────────────────────────────────────────────────


def _stream_hooks(
    transport: SyncTransport,
    run_id: str,
    span_id: str,
    model: str,
    messages: list[Any],
    t0: float,
) -> tuple[Observe, Finish]:
    """Build the event observer and the one-shot recorder for a streamed call.

    Input and cache tokens arrive on ``message_start``; the running output token
    count (and, on newer API versions, updated input/cache counts) arrives on
    ``message_delta``.
    """
    acc: dict[str, Any] = {
        "id": None,
        "usage": {},
        "text": [],
        "stop_reason": None,
    }
    usage_fields = (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    )

    def _merge_usage(usage: Any) -> None:
        if usage is None:
            return
        for field in usage_fields:
            value = getattr(usage, field, None)
            if isinstance(value, int):
                acc["usage"][field] = value

    def observe(event: Any) -> None:
        event_type = getattr(event, "type", None)
        if event_type == "message_start":
            message = getattr(event, "message", None)
            acc["id"] = getattr(message, "id", None)
            _merge_usage(getattr(message, "usage", None))
        elif event_type == "content_block_delta":
            delta = getattr(event, "delta", None)
            text = getattr(delta, "text", None)
            if isinstance(text, str):
                acc["text"].append(text)
        elif event_type == "message_delta":
            _merge_usage(getattr(event, "usage", None))
            stop_reason = getattr(getattr(event, "delta", None), "stop_reason", None)
            if stop_reason:
                acc["stop_reason"] = stop_reason

    def finish(outcome: StreamOutcome, exc: BaseException | None) -> None:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        usage = SimpleNamespace(**acc["usage"]) if acc["usage"] else None
        text = "".join(acc["text"])
        result = SimpleNamespace(
            id=acc["id"],
            usage=usage,
            content=[SimpleNamespace(type="text", text=text)] if text else [],
            stop_reason=acc["stop_reason"],
        )
        if outcome == "success":
            transport.enqueue(
                _build_span_end(run_id, span_id, "succeeded", messages, result)
            )
            transport.enqueue(
                _build_provider_call(run_id, span_id, model, result, latency_ms)
            )
            transport.enqueue(_build_run_end(run_id, "succeeded", result))
            return
        partial = result if usage is not None else None
        transport.enqueue(_build_span_end(run_id, span_id, "failed", messages, None))
        error_event = _build_provider_call_error(
            run_id,
            span_id,
            model,
            exc if isinstance(exc, Exception) else Exception("stream failed"),
            latency_ms,
        )
        # Tokens already reported by the provider were still consumed.
        if partial is not None:
            usage_event = _build_provider_call(
                run_id, span_id, model, partial, latency_ms
            )
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                if key in usage_event:
                    error_event[key] = usage_event[key]
        transport.enqueue(error_event)
        transport.enqueue(_build_run_end(run_id, "failed", partial))

    return observe, finish


# ── Event builders ─────────────────────────────────────────────────────────────


def _build_messages_payload(kwargs: dict[str, Any]) -> list[Any]:
    """Build a unified messages list including system prompt if present."""
    msgs = _safe_serialize(kwargs.get("messages", []))
    system = kwargs.get("system")
    if system:
        # Prepend as a synthetic system message for consistency with OpenAI format
        if isinstance(system, str):
            msgs = [{"role": "system", "content": system}] + msgs
        elif isinstance(system, list):
            # List of content blocks — join text parts
            text = " ".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in system
            )
            msgs = [{"role": "system", "content": text}] + msgs
    return list(msgs)


def _build_run_start(
    run_id: str,
    ctx: dict[str, str | None],
    started_at: datetime,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_type": "run_start",
        "run_id": run_id,
        "started_at": started_at.isoformat(),
    }
    for key in ("end_user_id", "session_id", "feature_tag", "deployment_version"):
        if ctx.get(key):
            event[key] = ctx[key]
    return event


def _build_span_start(
    run_id: str,
    span_id: str,
    model: str,
    started_at: datetime,
) -> dict[str, Any]:
    return {
        "event_type": "span_start",
        "run_id": run_id,
        "span_id": span_id,
        "span_type": "llm",
        "name": f"anthropic:{model}",
        "started_at": started_at.isoformat(),
    }


def _build_span_end(
    run_id: str,
    span_id: str,
    status: str,
    messages: list[Any],
    result: Any,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_type": "span_end",
        "run_id": run_id,
        "span_id": span_id,
        "status": status,
        "ended_at": datetime.now(UTC).isoformat(),
    }
    metadata: dict[str, Any] = {"messages": messages}
    if result is not None:
        response_text = _extract_text(result)
        if response_text:
            metadata["response"] = response_text
        stop_reason = getattr(result, "stop_reason", None)
        if stop_reason:
            metadata["finish_reason"] = stop_reason
    event["metadata"] = metadata
    return event


def _extract_text(result: Any) -> str | None:
    """Extract text content from an Anthropic Message response."""
    content = getattr(result, "content", None)
    if not content:
        return None
    parts: list[str] = []
    for block in content:
        block_type = getattr(block, "type", None)
        if block_type == "text":
            parts.append(getattr(block, "text", ""))
        elif block_type == "tool_use":
            # Include tool name so it's visible in payload viewer
            name = getattr(block, "name", "tool")
            parts.append(f"[tool_use:{name}]")
    return "\n".join(parts) if parts else None


def _build_run_end(
    run_id: str,
    status: str,
    result: Any,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_type": "run_end",
        "run_id": run_id,
        "status": status,
        "ended_at": datetime.now(UTC).isoformat(),
    }
    if result is not None:
        usage = getattr(result, "usage", None)
        if usage:
            in_tok = getattr(usage, "input_tokens", None)
            out_tok = getattr(usage, "output_tokens", None)
            if in_tok is not None:
                event["total_input_tokens"] = in_tok
            if out_tok is not None:
                event["total_output_tokens"] = out_tok
    return event


def _build_provider_call(
    run_id: str,
    span_id: str,
    model: str,
    result: Any,
    latency_ms: int,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_type": "provider_call",
        "run_id": run_id,
        "span_id": span_id,
        "provider": "anthropic",
        "model": model,
        "latency_ms": latency_ms,
        "status": "success",
    }
    # Provider request ID — e.g. "msg_01XxYy..."; critical for invoice reconciliation
    req_id = getattr(result, "id", None)
    if req_id:
        event["provider_request_id"] = req_id

    usage = getattr(result, "usage", None)
    if usage:
        in_tok = getattr(usage, "input_tokens", None)
        out_tok = getattr(usage, "output_tokens", None)
        cache_read = getattr(usage, "cache_read_input_tokens", None)
        cache_write = getattr(usage, "cache_creation_input_tokens", None)
        if in_tok is not None:
            event["input_tokens"] = in_tok
        if out_tok is not None:
            event["output_tokens"] = out_tok
        if cache_read is not None:
            event["cached_input_tokens"] = cache_read

        # Token detail breakdowns
        in_det: dict[str, int] = {}
        if cache_read is not None:
            in_det["cached_tokens"] = cache_read
        if cache_write is not None:
            in_det["cache_creation_tokens"] = cache_write
        if in_det:
            event["input_tokens_details"] = in_det

    return event


def _build_provider_call_error(
    run_id: str,
    span_id: str,
    model: str,
    exc: Exception,
    latency_ms: int,
) -> dict[str, Any]:
    return {
        "event_type": "provider_call",
        "run_id": run_id,
        "span_id": span_id,
        "provider": "anthropic",
        "model": model,
        "latency_ms": latency_ms,
        "status": "error",
        "error_type": type(exc).__name__,
    }
