"""The exact-cache Redis mirror gateway-rs reads (Wave 5.5): entries are copied with
their TTL, evicted entries leave it, and a hit or miss that gateway-rs served is counted
by the gateway writer the way the Python preflight counts its own."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from runledger_api.services import gateway, gateway_engine


def _entry(**kw: object) -> SimpleNamespace:
    base = {
        "id": uuid.uuid4(),
        "workspace_id": uuid.uuid4(),
        "cache_key": "k" * 64,
        "model": "gpt-4o-mini",
        "response_json": {"choices": [{"message": {"content": "hi"}}]},
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "expires_at": datetime.now(UTC) + timedelta(seconds=120),
    }
    return SimpleNamespace(**{**base, **kw})


@pytest.mark.asyncio
async def test_mirror_copies_entry_with_its_ttl() -> None:
    redis = AsyncMock()
    entry = _entry()
    with patch("runledger_api.core.redis.get_redis", AsyncMock(return_value=redis)):
        await gateway.mirror_cache_entry(entry)  # type: ignore[arg-type]
        await gateway.mirror_cache_entry(entry, only_if_absent=True)  # type: ignore[arg-type]
    key, value = redis.set.await_args_list[0].args
    assert key == f"rl:gateway:xcache:{entry.workspace_id}:{entry.cache_key}"
    stored = json.loads(value)
    assert stored == {
        "id": str(entry.id),
        "model": "gpt-4o-mini",
        "response": entry.response_json,
        "prompt_tokens": 5,
        "completion_tokens": 2,
    }
    assert 110 <= redis.set.await_args_list[0].kwargs["ex"] <= 120
    assert redis.set.await_args_list[0].kwargs["nx"] is False
    assert redis.set.await_args_list[1].kwargs["nx"] is True


@pytest.mark.asyncio
async def test_expired_entry_not_mirrored_and_redis_errors_swallowed() -> None:
    redis = AsyncMock()
    with patch("runledger_api.core.redis.get_redis", AsyncMock(return_value=redis)):
        await gateway.mirror_cache_entry(
            _entry(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )  # type: ignore[arg-type]
    redis.set.assert_not_awaited()
    broken = AsyncMock(side_effect=ConnectionError("down"))
    with patch("runledger_api.core.redis.get_redis", broken):
        await gateway.mirror_cache_entry(_entry())  # type: ignore[arg-type]
        await gateway.unmirror_cache_keys(uuid.uuid4(), ["a"])


@pytest.mark.asyncio
async def test_unmirror_deletes_evicted_keys() -> None:
    redis = AsyncMock()
    ws = uuid.uuid4()
    with patch("runledger_api.core.redis.get_redis", AsyncMock(return_value=redis)):
        await gateway.unmirror_cache_keys(ws, ["a", "b"])
        await gateway.unmirror_cache_keys(ws, [])
    redis.delete.assert_awaited_once_with(f"rl:gateway:xcache:{ws}:a", f"rl:gateway:xcache:{ws}:b")


@pytest.mark.asyncio
async def test_rust_miss_counts_a_miss() -> None:
    db = AsyncMock()
    outcome = AsyncMock()
    with patch("runledger_api.services.gateway_cache.record_cache_outcome", outcome):
        await gateway_engine._record_rust_cache(db, uuid.uuid4(), None, {"exact": "miss"})
    assert outcome.await_args.kwargs == {"hit": False, "commit": False}
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_rust_hit_bumps_counts_and_records_the_request() -> None:
    db = AsyncMock()
    ws, key, request_id, entry_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    outcome = AsyncMock()
    record = AsyncMock()
    cost = AsyncMock(return_value=Decimal("0.0042"))
    hit = {
        "entry_id": str(entry_id),
        "model": "gpt-4o-mini",
        "model_requested": "chat",
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "provider": "openai",
        "target_model": "gpt-4o-mini",
        "request_id": str(request_id),
        "workflow": "support",
        "decision": {"route": {"reason": "cache_hit"}},
    }
    with (
        patch("runledger_api.services.gateway_cache.record_cache_outcome", outcome),
        patch("runledger_api.services.gateway.record_gateway_request", record),
        patch("runledger_api.services.pricing.calculate_cost", cost),
    ):
        await gateway_engine._record_rust_cache(db, ws, key, {"exact": "hit", "hit": hit})
    db.execute.assert_awaited_once()  # the hit_count bump
    assert outcome.await_args.kwargs["hit"] is True
    assert outcome.await_args.kwargs["savings_usd"] == Decimal("0.0042")
    kw = record.await_args.kwargs
    assert kw["cache_hit"] is True and kw["req_status"] == "cache_hit"
    assert kw["request_id"] == request_id and kw["api_key_id"] == key
    assert kw["model_used"] == "gpt-4o-mini" and kw["workflow"] == "support"
    assert kw["commit"] is False and kw["count_route_usage"] is False
    assert kw["config_fingerprint"] == {"decision": hit["decision"]}
