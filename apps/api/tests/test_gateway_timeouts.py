"""Per-request timeout overrides never touch the shared route (review G-20)."""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from runledger_api.core.deps import require_gateway_internal
from runledger_api.main import app
from runledger_api.services import gateway_providers
from runledger_api.services.gateway import forward_request, stream_request
from runledger_api.services.gateway_providers import _http_timeout, timeout_override


def _route() -> SimpleNamespace:
    return SimpleNamespace(
        provider="openai", config={"completion_timeout_ms": 30_000}, timeout_ms=60_000
    )


def test_override_applies_to_its_kind_only_and_leaves_route_alone() -> None:
    route = _route()
    assert _http_timeout(route, stream=False) == 30.0
    with timeout_override(stream=False, timeout_ms=5_000):
        assert _http_timeout(route, stream=False) == 5.0
        assert _http_timeout(route, stream=True) == 60.0  # stream calls keep the route's
    assert _http_timeout(route, stream=False) == 30.0
    assert route.config == {"completion_timeout_ms": 30_000} and route.timeout_ms == 60_000


@pytest.mark.asyncio
async def test_forward_request_honours_completion_override(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []

    class Adapter:
        async def forward(self, route: Any, messages: Any, **_: Any) -> dict[str, Any]:
            seen.append(_http_timeout(route, stream=False))
            return {"ok": True}

    monkeypatch.setattr(gateway_providers, "get_adapter", lambda provider: Adapter())
    route = _route()
    await forward_request(route, [], None, None, timeout_override_ms=2_500)
    await forward_request(route, [], None, None)
    assert seen == [2.5, 30.0]
    assert route.config == {"completion_timeout_ms": 30_000} and route.timeout_ms == 60_000


@pytest.mark.asyncio
async def test_concurrent_requests_keep_their_own_override() -> None:
    route = _route()

    async def call(ms: int) -> float:
        with timeout_override(stream=False, timeout_ms=ms):
            await asyncio.sleep(0.01)
            return _http_timeout(route, stream=False)

    assert await asyncio.gather(call(1_000), call(9_000)) == [1.0, 9.0]


class _StreamAdapter:
    """A provider adapter whose stream records the stream timeout it sees per chunk."""

    def __init__(self) -> None:
        self.seen: list[float] = []

    async def stream(self, route: Any, messages: Any, **_: Any) -> Any:
        for chunk in (b"data: {}\n\n", b"data: {}\n\n", b"data: [DONE]\n\n"):
            self.seen.append(_http_timeout(route, stream=True))
            yield chunk


@pytest.mark.asyncio
async def test_stream_override_survives_a_consumer_in_another_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """provider-execute reads the first chunk in the endpoint and StreamingResponse the
    rest in its own task (another context). Holding the override across a yield made the
    reset raise after [DONE] and drop the connection (W5-0, spike #5)."""
    adapter = _StreamAdapter()
    monkeypatch.setattr(gateway_providers, "get_adapter", lambda provider: adapter)
    route = _route()
    chunks = stream_request(route, [], None, None, timeout_override_ms=4_000).__aiter__()
    first = await chunks.__anext__()

    async def rest() -> list[bytes]:
        return [chunk async for chunk in chunks]

    tail = await asyncio.create_task(rest())
    assert [first, *tail][-1] == b"data: [DONE]\n\n"
    assert adapter.seen == [4.0, 4.0, 4.0]
    assert _http_timeout(route, stream=True) == 60.0  # nothing leaked into this context


@pytest.mark.asyncio
async def test_streamed_provider_execute_with_timeout_ends_cleanly(
    monkeypatch: pytest.MonkeyPatch, client: AsyncClient, mock_db_session: Any
) -> None:
    """The whole stream arrives and the response completes (it used to be cut after
    [DONE] when a timeout was set)."""
    adapter = _StreamAdapter()
    monkeypatch.setattr(gateway_providers, "get_adapter", lambda provider: adapter)
    route = _route()
    mock_db_session.get = AsyncMock(return_value=route)
    app.dependency_overrides[require_gateway_internal] = lambda: None
    try:
        resp = await client.post(
            "/gateway/runtime/internal/provider-execute",
            json={
                "route_id": str(uuid.uuid4()),
                "request_body": {"messages": [{"role": "user", "content": "hi"}]},
                "stream": True,
                "timeout_ms": 2_000,
            },
        )
    finally:
        app.dependency_overrides.pop(require_gateway_internal, None)
    assert resp.status_code == 200
    assert resp.text.endswith("data: [DONE]\n\n")
    assert adapter.seen == [2.0, 2.0, 2.0]
