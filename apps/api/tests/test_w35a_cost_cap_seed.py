"""Wave 3.5 item 13: the route cost-cap counter seed is exact.

A request committed while a seed is being computed used to be lost until the hourly
re-seed. A seed is now written only if no request is mid-commit and no increment arrived
since the seeder read the counter's version, so each request counts exactly once.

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
        self.commit = AsyncMock()


async def test_usage_is_marked_before_commit_and_counted_after():
    db, redis, order = _Session(), AsyncMock(), []
    db.commit.side_effect = lambda: order.append("commit")
    redis.eval.side_effect = lambda script, *_a: order.append(
        "mark" if script == gateway_controls._MARK_INFLIGHT else "count"
    )
    ws, route = uuid.uuid4(), uuid.uuid4()
    gateway_controls.queue_route_usage(db, ws, route, 10, 5, status="success")
    gateway_controls.queue_route_usage(db, ws, route, 10, 5, status="cache_hit")
    gateway_controls.queue_route_usage(db, ws, None, 10, 5, status="success")
    gateway_controls.queue_route_usage(db, ws, route, 0, 0, status="success")
    await gateway_controls.commit_with_route_usage(db, redis=redis)
    assert order == ["mark", "commit", "count"]
    await gateway_controls.commit_with_route_usage(db, redis=redis)
    assert order[3:] == ["commit"]  # nothing queued: just the commit


async def test_failed_commit_counts_nothing_and_redis_errors_never_fail_it():
    ws, route = uuid.uuid4(), uuid.uuid4()
    db, redis = _Session(), AsyncMock()
    db.commit.side_effect = RuntimeError("rollback")
    gateway_controls.queue_route_usage(db, ws, route, 10, 5)
    with pytest.raises(RuntimeError):
        await gateway_controls.commit_with_route_usage(db, redis=redis)
    assert redis.eval.await_count == 1  # the marker only

    db, redis = _Session(), AsyncMock()
    redis.eval.side_effect = ConnectionError("down")
    gateway_controls.queue_route_usage(db, ws, route, 10, 5)
    await gateway_controls.commit_with_route_usage(db, redis=redis)
    db.commit.assert_awaited_once()


@needs_redis
async def test_request_already_in_the_sum_is_not_counted_twice(redis, monkeypatch):
    """The row commits, a seeder sums it in Postgres, and only then is its increment
    applied. Without the in-flight marker the seed would hold it twice."""
    _price_per_token(monkeypatch, Decimal("0.001"))
    ws, route, db = uuid.uuid4(), _route(), _Session()
    day_key, _ = gateway_controls.cost_cap_counter_keys(ws, route.id, datetime.now(UTC))
    committed = MagicMock()
    committed.one.return_value = SimpleNamespace(total_input=30, total_output=10)
    seeder = AsyncMock()
    seeder.execute = AsyncMock(return_value=committed)

    async def commit_then_seed():
        await gateway_controls.check_cost_cap(seeder, route, ws, redis)

    db.commit.side_effect = commit_then_seed
    gateway_controls.queue_route_usage(db, ws, route.id, 30, 10)
    await gateway_controls.commit_with_route_usage(db, redis=redis)
    assert await redis.exists(day_key) == 0  # seed dropped, not doubled

    await gateway_controls.check_cost_cap(seeder, route, ws, redis)
    assert await redis.hgetall(day_key) == {"in": "30", "out": "10"}


@needs_redis
async def test_abandoned_marker_stops_blocking_seeds(redis, monkeypatch):
    _price_per_token(monkeypatch, Decimal("0.001"))
    ws, route = uuid.uuid4(), _route()
    day_key, _ = gateway_controls.cost_cap_counter_keys(ws, route.id, datetime.now(UTC))
    await redis.zadd(f"{day_key}:p", {"crashed": datetime.now(UTC).timestamp() - 120})
    result = MagicMock()
    result.one.return_value = SimpleNamespace(total_input=1, total_output=1)
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    await gateway_controls.check_cost_cap(db, route, ws, redis)
    assert await redis.hgetall(day_key) == {"in": "1", "out": "1"}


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
