"""Wave 3.5 item 13: the route cost-cap counter seed is exact.

A request committed while a seed is being computed used to be lost until the hourly
re-seed. Increments now apply only after commit, and the seed is written only if no
increment arrived since the seeder read the counter's version key.

The Redis tests run the real Lua scripts and skip unless ``RUNLEDGER_TEST_REDIS_URL``
points at a throwaway Redis::

    docker run -d --name w35a-redis -p 127.0.0.1:56379:6379 redis:7
    RUNLEDGER_TEST_REDIS_URL=redis://127.0.0.1:56379/0 uv run pytest tests/test_w35a_cost_cap_seed.py
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from runledger_api.services import gateway_controls

REDIS_URL = os.getenv("RUNLEDGER_TEST_REDIS_URL", "")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="set RUNLEDGER_TEST_REDIS_URL")


@pytest.fixture
async def redis():
    from redis.asyncio import Redis

    client = Redis.from_url(REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


def _route():
    return SimpleNamespace(
        id=uuid.uuid4(),
        daily_cost_limit_usd=Decimal("1.00"),
        monthly_cost_limit_usd=None,
        provider="openai",
        target_model="gpt-4o-mini",
    )


def _price_per_token(monkeypatch, usd_per_token: Decimal) -> None:
    async def rates(*_a, **_k):
        return Decimal("1"), Decimal("1")

    async def cost(_db, row, **_k):
        return Decimal(int(row.total_input or 0) + int(row.total_output or 0)) * usd_per_token

    monkeypatch.setattr(gateway_controls, "_lookup_model_rates", rates)
    monkeypatch.setattr(gateway_controls, "_route_cost", cost)


class _Session:
    """Stands in for AsyncSession: ``sync_session.info`` is where usage is queued."""

    def __init__(self):
        self.sync_session = SimpleNamespace(info={})


async def test_usage_is_queued_until_apply_and_dropped_without_it():
    db = _Session()
    redis = AsyncMock()
    ws, route = uuid.uuid4(), uuid.uuid4()
    gateway_controls.queue_route_usage(db, ws, route, 10, 5, status="success")
    gateway_controls.queue_route_usage(db, ws, route, 10, 5, status="cache_hit")
    gateway_controls.queue_route_usage(db, ws, None, 10, 5, status="success")
    gateway_controls.queue_route_usage(db, ws, route, 0, 0, status="success")
    redis.eval.assert_not_awaited()  # nothing reaches Redis before commit
    assert len(db.sync_session.info["rl_costcap_pending"]) == 1

    await gateway_controls.apply_route_usage(db, redis=redis)
    redis.eval.assert_awaited_once()
    assert "rl_costcap_pending" not in db.sync_session.info

    # A rolled-back transaction never calls apply: its usage is simply never sent.
    await gateway_controls.apply_route_usage(db, redis=redis)
    redis.eval.assert_awaited_once()


@needs_redis
async def test_request_committed_during_seed_is_not_lost(redis, monkeypatch):
    """Postgres sum says 40+20; while that sum runs, a request with 30+10 commits and
    notes its usage. The stale seed must be dropped, and the next check must see both."""
    _price_per_token(monkeypatch, Decimal("0.01"))
    ws, route = uuid.uuid4(), _route()
    day_key, _month_key = gateway_controls.cost_cap_counter_keys(ws, route.id, datetime.now(UTC))

    stale = MagicMock()
    stale.one.return_value = SimpleNamespace(total_input=40, total_output=20)
    fresh = MagicMock()
    fresh.one.return_value = SimpleNamespace(total_input=70, total_output=30)
    calls = {"n": 0}

    async def execute(_stmt):
        calls["n"] += 1
        if calls["n"] <= 2:
            # The concurrent request commits between the version read and the seed write.
            await gateway_controls.note_route_usage(
                ws, route.id, 30, 10, status="success", redis=redis
            )
            return stale
        return fresh

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=execute)

    await gateway_controls.check_cost_cap(db, route, ws, redis)  # $0.60 + race, under $1
    assert await redis.exists(day_key) == 0, "a seed computed during a commit must be dropped"

    # Next check re-seeds from Postgres, which now includes the request: $1.00 → blocked.
    with pytest.raises(Exception) as exc:
        await gateway_controls.check_cost_cap(db, route, ws, redis)
    assert exc.value.headers["X-Cost-Cap-Reason"] == "daily_limit_exceeded"
    assert await redis.hgetall(day_key) == {"in": "70", "out": "30"}


@needs_redis
async def test_seed_is_kept_when_nothing_was_recorded_meanwhile(redis, monkeypatch):
    _price_per_token(monkeypatch, Decimal("0.01"))
    ws, route = uuid.uuid4(), _route()
    day_key, month_key = gateway_controls.cost_cap_counter_keys(ws, route.id, datetime.now(UTC))
    # Usage noted long before this seed (version already 1) doesn't block the seed.
    await gateway_controls.note_route_usage(ws, route.id, 5, 5, status="success", redis=redis)
    assert await redis.get(f"{day_key}:v") == "1"

    result = MagicMock()
    result.one.return_value = SimpleNamespace(total_input=40, total_output=20)
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    await gateway_controls.check_cost_cap(db, route, ws, redis)
    assert await redis.hgetall(day_key) == {"in": "40", "out": "20"}
    assert await redis.hgetall(month_key) == {"in": "40", "out": "20"}

    # Seeded hashes now take increments directly.
    await gateway_controls.note_route_usage(ws, route.id, 1, 2, status="success", redis=redis)
    assert await redis.hgetall(day_key) == {"in": "41", "out": "22"}
