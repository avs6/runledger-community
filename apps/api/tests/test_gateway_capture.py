"""Gateway runs keep their conversation by the capture policy (Wave 5.5 #13): the same
resolver and scrubbing as ingested runs, nothing under METADATA_ONLY, and never a
response a post-call guardrail blocked."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from runledger_api.routers import gateway_runtime
from runledger_api.services.capture_policy import CaptureResolver
from runledger_api.services.gateway_hotpath import ttl_cache


def _body() -> SimpleNamespace:
    return SimpleNamespace(
        prepared_messages=[{"role": "user", "content": "mail jane@example.com please"}],
        response_json={"choices": [{"message": {"role": "assistant", "content": "done"}}]},
    )


def _run(feature: str) -> SimpleNamespace:
    return SimpleNamespace(api_key_id=None, end_user_id=None, feature_tag=feature, intent=None)


async def _capture(
    resolver: CaptureResolver, feature: str, *, blocked: bool = False
) -> dict | None:
    ws = uuid.uuid4()
    ttl_cache.pop(("capture_resolver", str(ws)))
    with patch.object(gateway_runtime, "load_resolver", AsyncMock(return_value=resolver)):
        return await gateway_runtime._gateway_capture(
            AsyncMock(),
            ws,
            _run(feature),
            _body(),
            blocked=blocked,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_full_scope_keeps_the_scrubbed_conversation() -> None:
    resolver = CaptureResolver(scopes={("feature_tag", "checkout"): ("FULL", 1.0)})
    got = await _capture(resolver, "checkout")
    assert got is not None
    assert got["response"] == {"role": "assistant", "content": "done"}
    assert "jane@example.com" not in str(got["messages"])  # PII scrubbed like ingest


@pytest.mark.asyncio
async def test_metadata_only_keeps_nothing() -> None:
    resolver = CaptureResolver(scopes={("feature_tag", "checkout"): ("FULL", 1.0)})
    assert await _capture(resolver, "other") is None  # workspace default: METADATA_ONLY


@pytest.mark.asyncio
async def test_a_blocked_response_is_not_kept() -> None:
    resolver = CaptureResolver(default=("FULL", 1.0))
    got = await _capture(resolver, "x", blocked=True)
    assert got is not None and "response" not in got and got["messages"]
