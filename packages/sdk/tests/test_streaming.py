"""
Streaming (``stream=True``) instrumentation tests for OpenAI and Anthropic.

These drive the real ``openai`` / ``anthropic`` clients against an
``httpx.MockTransport`` that serves Server-Sent Events, so the patched
``create`` sees the SDKs' genuine ``Stream`` / ``AsyncStream`` objects.
"""

from __future__ import annotations

import json
from collections.abc import Iterator  # noqa: TC003 (used at runtime by fixtures)
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest

openai = pytest.importorskip("openai")
anthropic = pytest.importorskip("anthropic")

import runledger_sdk.anthropic as rl_anthropic  # noqa: E402
import runledger_sdk.openai as rl_openai  # noqa: E402
from runledger_sdk.context import _run_id  # noqa: E402
from runledger_sdk.transport import SyncTransport  # noqa: E402

# ── Helpers ────────────────────────────────────────────────────────────────────


def _transport() -> tuple[Any, list[dict[str, Any]]]:
    events: list[dict[str, Any]] = []
    transport = MagicMock(spec=SyncTransport)
    transport.budget_check = False
    transport.tool_enforcement = False
    transport._local = True
    transport.enqueue = events.append
    return transport, events


def _types(events: list[dict[str, Any]]) -> list[str]:
    return [e["event_type"] for e in events]


def _one(events: list[dict[str, Any]], event_type: str) -> dict[str, Any]:
    matches = [e for e in events if e["event_type"] == event_type]
    assert len(matches) == 1, f"expected one {event_type}, got {len(matches)}"
    return matches[0]


def _sse_body(frames: list[str], fail_after: int | None = None) -> Iterator[bytes]:
    for i, frame in enumerate(frames):
        if fail_after is not None and i == fail_after:
            raise httpx.ReadError("connection reset mid-stream")
        yield frame.encode()


class _SyncBody(httpx.SyncByteStream):
    def __init__(self, frames: list[str], fail_after: int | None) -> None:
        self._frames = frames
        self._fail_after = fail_after

    def __iter__(self) -> Iterator[bytes]:
        yield from _sse_body(self._frames, self._fail_after)


class _AsyncBody(httpx.AsyncByteStream):
    def __init__(self, frames: list[str], fail_after: int | None) -> None:
        self._frames = frames
        self._fail_after = fail_after

    async def __aiter__(self) -> Any:
        for chunk in _sse_body(self._frames, self._fail_after):
            yield chunk


def _handler(
    frames: list[str], fail_after: int | None = None, is_async: bool = False
) -> Any:
    def handle(request: httpx.Request) -> httpx.Response:
        body: Any = (
            _AsyncBody(frames, fail_after)
            if is_async
            else _SyncBody(frames, fail_after)
        )
        return httpx.Response(
            200, headers={"content-type": "text/event-stream"}, stream=body
        )

    return handle


# ── OpenAI fixtures ────────────────────────────────────────────────────────────


def _oa_chunk(content: str | None, **extra: Any) -> str:
    data: dict[str, Any] = {
        "id": "chatcmpl-stream1",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "gpt-4o-mini",
        "choices": []
        if content is None
        else [{"index": 0, "delta": {"content": content}, "finish_reason": None}],
    }
    data.update(extra)
    return f"data: {json.dumps(data)}\n\n"


OA_TEXT = [
    _oa_chunk("Hel"),
    _oa_chunk("lo"),
    _oa_chunk(
        None,
        choices=[{"index": 0, "delta": {"content": "!"}, "finish_reason": "stop"}],
    ),
]
OA_USAGE = _oa_chunk(
    None, usage={"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15}
)
OA_DONE = "data: [DONE]\n\n"


@pytest.fixture()
def oa_events() -> Iterator[list[dict[str, Any]]]:
    rl_openai.uninstrument_openai()
    rl_openai._patched = False
    transport, events = _transport()
    rl_openai.instrument_openai(transport)
    _run_id.set(None)
    yield events
    rl_openai.uninstrument_openai()


def _oa_client(frames: list[str], fail_after: int | None = None) -> Any:
    return openai.OpenAI(
        api_key="sk-test",
        max_retries=0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(_handler(frames, fail_after))
        ),
    )


def _oa_async_client(frames: list[str], fail_after: int | None = None) -> Any:
    return openai.AsyncOpenAI(
        api_key="sk-test",
        max_retries=0,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(frames, fail_after, is_async=True))
        ),
    )


# ── OpenAI: sync ───────────────────────────────────────────────────────────────


def test_openai_stream_normal(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_client([*OA_TEXT, OA_DONE])
    stream = client.chat.completions.create(
        model="gpt-4o-mini", messages=[], stream=True
    )

    assert isinstance(stream, openai.Stream)
    # Nothing is recorded as finished until the stream is read.
    assert _types(oa_events) == ["run_start", "span_start"]

    text = "".join(c.choices[0].delta.content or "" for c in stream if c.choices)
    assert text == "Hello!"

    assert _types(oa_events) == [
        "run_start",
        "span_start",
        "span_end",
        "provider_call",
        "run_end",
    ]
    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "success"
    assert pc["provider_request_id"] == "chatcmpl-stream1"
    assert "input_tokens" not in pc
    span_end = _one(oa_events, "span_end")
    assert span_end["status"] == "succeeded"
    assert span_end["metadata"]["response"] == "Hello!"
    assert span_end["metadata"]["finish_reason"] == "stop"
    assert _one(oa_events, "run_end")["status"] == "succeeded"


def test_openai_stream_with_usage(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_client([*OA_TEXT, OA_USAGE, OA_DONE])
    with client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[],
        stream=True,
        stream_options={"include_usage": True},
    ) as stream:
        for _ in stream:
            pass

    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "success"
    assert pc["input_tokens"] == 12
    assert pc["output_tokens"] == 3
    run_end = _one(oa_events, "run_end")
    assert run_end["total_input_tokens"] == 12
    assert run_end["total_output_tokens"] == 3


def test_openai_stream_aborted(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_client([*OA_TEXT, OA_DONE])
    stream = client.chat.completions.create(
        model="gpt-4o-mini", messages=[], stream=True
    )
    for _ in stream:
        break
    stream.close()
    stream.close()  # a second close is harmless and does not re-record

    assert _types(oa_events) == [
        "run_start",
        "span_start",
        "span_end",
        "provider_call",
        "run_end",
    ]
    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "AbortError"
    assert _one(oa_events, "span_end")["status"] == "failed"
    assert _one(oa_events, "run_end")["status"] == "failed"


def test_openai_stream_errors_midway(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_client([*OA_TEXT, OA_DONE], fail_after=2)
    stream = client.chat.completions.create(
        model="gpt-4o-mini", messages=[], stream=True
    )
    got: list[str] = []
    with pytest.raises(httpx.ReadError):
        for chunk in stream:
            got.append(chunk.choices[0].delta.content or "")
    assert got == ["Hel", "lo"]

    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "ReadError"
    assert _one(oa_events, "run_end")["status"] == "failed"


def test_openai_non_streaming_unchanged(oa_events: list[dict[str, Any]]) -> None:
    body = {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hi"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
    }
    client = openai.OpenAI(
        api_key="sk-test",
        max_retries=0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body))
        ),
    )
    client.chat.completions.create(model="gpt-4o-mini", messages=[])
    pc = _one(oa_events, "provider_call")
    assert pc["input_tokens"] == 5
    assert pc["status"] == "success"


# ── OpenAI: async ──────────────────────────────────────────────────────────────


async def test_openai_async_stream_with_usage(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_async_client([*OA_TEXT, OA_USAGE, OA_DONE])
    stream = await client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[],
        stream=True,
        stream_options={"include_usage": True},
    )
    assert isinstance(stream, openai.AsyncStream)
    async for _ in stream:
        pass

    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "success"
    assert pc["input_tokens"] == 12
    assert pc["output_tokens"] == 3


async def test_openai_async_stream_aborted(oa_events: list[dict[str, Any]]) -> None:
    client = _oa_async_client([*OA_TEXT, OA_DONE])
    stream = await client.chat.completions.create(
        model="gpt-4o-mini", messages=[], stream=True
    )
    async for _ in stream:
        break
    await stream.close()

    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "AbortError"


async def test_openai_async_stream_errors_midway(
    oa_events: list[dict[str, Any]],
) -> None:
    client = _oa_async_client([*OA_TEXT, OA_DONE], fail_after=1)
    stream = await client.chat.completions.create(
        model="gpt-4o-mini", messages=[], stream=True
    )
    with pytest.raises(httpx.ReadError):
        async for _ in stream:
            pass

    pc = _one(oa_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "ReadError"


# ── Anthropic ──────────────────────────────────────────────────────────────────


def _an_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps({'type': event, **data})}\n\n"


AN_FRAMES = [
    _an_event(
        "message_start",
        {
            "message": {
                "id": "msg_stream1",
                "type": "message",
                "role": "assistant",
                "model": "claude-sonnet-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 25,
                    "output_tokens": 1,
                    "cache_read_input_tokens": 10,
                },
            }
        },
    ),
    _an_event(
        "content_block_start",
        {"index": 0, "content_block": {"type": "text", "text": ""}},
    ),
    _an_event(
        "content_block_delta",
        {"index": 0, "delta": {"type": "text_delta", "text": "Hi "}},
    ),
    _an_event(
        "content_block_delta",
        {"index": 0, "delta": {"type": "text_delta", "text": "there"}},
    ),
    _an_event("content_block_stop", {"index": 0}),
    _an_event(
        "message_delta",
        {
            "delta": {"stop_reason": "end_turn", "stop_sequence": None},
            "usage": {"output_tokens": 7},
        },
    ),
    _an_event("message_stop", {}),
]


@pytest.fixture()
def an_events() -> Iterator[list[dict[str, Any]]]:
    rl_anthropic.uninstrument_anthropic()
    rl_anthropic._patched = False
    transport, events = _transport()
    rl_anthropic.instrument_anthropic(transport)
    _run_id.set(None)
    yield events
    rl_anthropic.uninstrument_anthropic()


def _an_client(frames: list[str], fail_after: int | None = None) -> Any:
    return anthropic.Anthropic(
        api_key="sk-ant-test",
        max_retries=0,
        http_client=httpx.Client(
            transport=httpx.MockTransport(_handler(frames, fail_after))
        ),
    )


def _an_kwargs() -> dict[str, Any]:
    return {
        "model": "claude-sonnet-5-5",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
    }


def test_anthropic_stream_with_usage(an_events: list[dict[str, Any]]) -> None:
    stream = _an_client(AN_FRAMES).messages.create(**_an_kwargs())
    assert isinstance(stream, anthropic.Stream)
    assert _types(an_events) == ["run_start", "span_start"]
    for _ in stream:
        pass

    assert _types(an_events) == [
        "run_start",
        "span_start",
        "span_end",
        "provider_call",
        "run_end",
    ]
    pc = _one(an_events, "provider_call")
    assert pc["status"] == "success"
    assert pc["provider_request_id"] == "msg_stream1"
    assert pc["input_tokens"] == 25
    assert pc["output_tokens"] == 7
    assert pc["cached_input_tokens"] == 10
    span_end = _one(an_events, "span_end")
    assert span_end["metadata"]["response"] == "Hi there"
    assert span_end["metadata"]["finish_reason"] == "end_turn"


def test_anthropic_stream_aborted(an_events: list[dict[str, Any]]) -> None:
    with _an_client(AN_FRAMES).messages.create(**_an_kwargs()) as stream:
        for event in stream:
            if event.type == "content_block_delta":
                break

    pc = _one(an_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "AbortError"
    # message_start already reported the input tokens.
    assert pc["input_tokens"] == 25
    assert _one(an_events, "run_end")["status"] == "failed"


def test_anthropic_stream_errors_midway(an_events: list[dict[str, Any]]) -> None:
    stream = _an_client(AN_FRAMES, fail_after=3).messages.create(**_an_kwargs())
    with pytest.raises(httpx.ReadError):
        for _ in stream:
            pass

    pc = _one(an_events, "provider_call")
    assert pc["status"] == "error"
    assert pc["error_type"] == "ReadError"
    assert _one(an_events, "run_end")["status"] == "failed"


async def test_anthropic_async_stream(an_events: list[dict[str, Any]]) -> None:
    client = anthropic.AsyncAnthropic(
        api_key="sk-ant-test",
        max_retries=0,
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(_handler(AN_FRAMES, is_async=True))
        ),
    )
    stream = await client.messages.create(**_an_kwargs())
    async for _ in stream:
        pass

    pc = _one(an_events, "provider_call")
    assert pc["status"] == "success"
    assert pc["output_tokens"] == 7
