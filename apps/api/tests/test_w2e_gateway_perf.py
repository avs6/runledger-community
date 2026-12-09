"""Stream W2-E: per-key tier limits with real tokens (review G-02), route cost caps on
Redis counters and batched guardrail events (review cd:gw-perf).

The Redis-backed tests run the real Lua scripts and skip unless
``RUNLEDGER_TEST_REDIS_URL`` points at a throwaway Redis::

    docker run -d --name w2e-redis -p 127.0.0.1:56390:6379 redis:7-alpine
    RUNLEDGER_TEST_REDIS_URL=redis://127.0.0.1:56390/0 uv run pytest tests/test_w2e_gateway_perf.py
"""

from __future__ import annotations

import os
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from runledger_api.services import budget_tier_enforcement as bte
from runledger_api.services import gateway_controls

REDIS_URL = os.getenv("RUNLEDGER_TEST_REDIS_URL", "")
needs_redis = pytest.mark.skipif(not REDIS_URL, reason="set RUNLEDGER_TEST_REDIS_URL")


def _tier(**kw):
    base = {
        "id": uuid.uuid4(),
        "name": "starter",
        "allowed_models": None,
        "rpm_limit": None,
        "tpm_limit": None,
        "max_spend_usd": None,
        "period_type": "monthly",
    }
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.fixture
async def redis():
    from redis.asyncio import Redis

    client = Redis.from_url(REDIS_URL, decode_responses=True)
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


# ── G-02: one tier resolver for every tier limit ────────────────────────────────


async def test_spend_cap_resolves_the_keys_own_tier(monkeypatch):
    """gateway_controls.resolve_key_tier passes the key's budget_tier_id to the shared
    resolver, so the spend cap uses the key's tier, not the workspace default."""
    key_tier_id = uuid.uuid4()
    db = AsyncMock()
    db.get = AsyncMock(return_value=SimpleNamespace(budget_tier_id=key_tier_id))
    seen = {}

    async def fake_resolve(_db, ws, tier_id):
        seen["tier_id"] = tier_id
        return _tier(id=tier_id, name="gold")

    monkeypatch.setattr(bte, "resolve_key_tier", fake_resolve)
    tier = await gateway_controls.resolve_key_tier(db, uuid.uuid4(), uuid.uuid4())
    assert seen["tier_id"] == key_tier_id
    assert tier.name == "gold"


async def test_key_tier_breach_uses_key_spend_against_key_tier(monkeypatch):
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=None)
    monkeypatch.setattr(
        gateway_controls,
        "resolve_key_tier",
        AsyncMock(return_value=_tier(name="small", max_spend_usd=Decimal("1.00"))),
    )
    monkeypatch.setattr(
        gateway_controls, "key_period_spend", AsyncMock(return_value=Decimal("1.5"))
    )
    assert (
        await gateway_controls.key_tier_breach(AsyncMock(), redis, uuid.uuid4(), uuid.uuid4())
        == "budget_tier:small"
    )


async def test_settle_without_usage_or_reservation_is_noop():
    redis = AsyncMock()
    redis.getdel = AsyncMock(return_value=None)
    assert await bte.settle_tier_tokens(redis, uuid.uuid4(), None, None) is None
    assert await bte.settle_tier_tokens(redis, None, 10, 10) is None
    assert await bte.settle_tier_tokens(redis, uuid.uuid4(), 10, 10) is None


@needs_redis
async def test_tpm_counts_real_tokens_after_the_call(redis, monkeypatch):
    """Preflight reserves an estimate; finalize settles it to the real usage, so the
    remaining capacity reflects real tokens (review G-02)."""
    monkeypatch.setattr(bte, "resolve_key_tier", AsyncMock(return_value=_tier(tpm_limit=1000)))
    key = SimpleNamespace(id=uuid.uuid4(), budget_tier_id=None)
    msgs = [{"role": "user", "content": "x" * 400}]  # 100 prompt + 500 max_tokens = 600
    req1 = uuid.uuid4()
    await bte.enforce_key_tier(
        AsyncMock(),
        redis,
        workspace_id=uuid.uuid4(),
        api_key=key,
        model="smart",
        messages=msgs,
        max_tokens=500,
        request_id=req1,
    )
    # A second 600-token estimate would overflow 1000 before settlement…
    with pytest.raises(HTTPException) as exc:
        await bte.enforce_key_tier(
            AsyncMock(),
            redis,
            workspace_id=uuid.uuid4(),
            api_key=key,
            model="smart",
            messages=msgs,
            max_tokens=500,
        )
    assert exc.value.headers["X-RunLedger-Limit-Reason"] == "tier_tpm"
    # …but the real call used only 150 tokens: settle frees the rest.
    assert await bte.settle_tier_tokens(redis, req1, 100, 50) == 150 - 600
    await bte.enforce_key_tier(
        AsyncMock(),
        redis,
        workspace_id=uuid.uuid4(),
        api_key=key,
        model="smart",
        messages=msgs,
        max_tokens=500,
    )
    # Settling twice does nothing (the reservation is consumed).
    assert await bte.settle_tier_tokens(redis, req1, 100, 50) is None


@needs_redis
async def test_tpm_settle_can_raise_usage_above_the_estimate(redis, monkeypatch):
    monkeypatch.setattr(bte, "resolve_key_tier", AsyncMock(return_value=_tier(tpm_limit=1000)))
    key = SimpleNamespace(id=uuid.uuid4(), budget_tier_id=None)
    req = uuid.uuid4()
    await bte.enforce_key_tier(
        AsyncMock(),
        redis,
        workspace_id=uuid.uuid4(),
        api_key=key,
        model="smart",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=10,
        request_id=req,
    )
    # Real usage 990 tokens (the model ignored max_tokens): the window is now full.
    await bte.settle_tier_tokens(redis, req, 500, 490)
    with pytest.raises(HTTPException):
        await bte.enforce_key_tier(
            AsyncMock(),
            redis,
            workspace_id=uuid.uuid4(),
            api_key=key,
            model="smart",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=10,
        )


# ── cd:gw-perf: route cost caps on Redis counters ───────────────────────────────


def _route(**kw):
    base = {
        "id": uuid.uuid4(),
        "daily_cost_limit_usd": Decimal("1.00"),
        "monthly_cost_limit_usd": None,
        "provider": "openai",
        "target_model": "gpt-4o-mini",
    }
    base.update(kw)
    return SimpleNamespace(**base)


def _db_with_totals(total_in: int, total_out: int) -> AsyncMock:
    db = AsyncMock()
    result = MagicMock()
    result.one.return_value = SimpleNamespace(total_input=total_in, total_output=total_out)
    db.execute = AsyncMock(return_value=result)
    return db


def _price_per_token(monkeypatch, usd_per_token: Decimal) -> None:
    async def rates(*_a, **_k):
        return Decimal("1"), Decimal("1")

    async def cost(_db, row, **_k):
        return Decimal(int(row.total_input or 0) + int(row.total_output or 0)) * usd_per_token

    monkeypatch.setattr(gateway_controls, "_lookup_model_rates", rates)
    monkeypatch.setattr(gateway_controls, "_route_cost", cost)


async def test_note_route_usage_skips_cache_hits_and_empty_calls():
    redis = AsyncMock()
    ws, route = uuid.uuid4(), uuid.uuid4()
    await gateway_controls.note_route_usage(ws, route, 10, 5, status="cache_hit", redis=redis)
    await gateway_controls.note_route_usage(ws, route, 0, 0, status="success", redis=redis)
    await gateway_controls.note_route_usage(ws, None, 10, 5, status="success", redis=redis)
    redis.eval.assert_not_awaited()
    await gateway_controls.note_route_usage(ws, route, 10, 5, status="success", redis=redis)
    redis.eval.assert_awaited_once()


async def test_cost_cap_falls_back_to_postgres_when_redis_fails(monkeypatch):
    _price_per_token(monkeypatch, Decimal("0.01"))
    redis = AsyncMock()
    redis.hmget = AsyncMock(side_effect=ConnectionError("down"))
    db = _db_with_totals(80, 30)  # 110 tokens * $0.01 = $1.10 > $1.00
    with pytest.raises(HTTPException) as exc:
        await gateway_controls.check_cost_cap(db, _route(), uuid.uuid4(), redis)
    assert exc.value.headers["X-Cost-Cap-Reason"] == "daily_limit_exceeded"


@needs_redis
async def test_cost_cap_seeds_from_postgres_then_counts_in_redis(redis, monkeypatch):
    _price_per_token(monkeypatch, Decimal("0.01"))
    ws, route = uuid.uuid4(), _route()
    db = _db_with_totals(40, 20)  # $0.60 so far
    await gateway_controls.check_cost_cap(db, route, ws, redis)  # seeds both windows
    assert db.execute.await_count == 2

    # Later checks read Redis only; recorded requests move the counter.
    db.execute.reset_mock()
    await gateway_controls.note_route_usage(ws, route.id, 20, 10, status="success", redis=redis)
    await gateway_controls.check_cost_cap(db, route, ws, redis)  # $0.90, under
    await gateway_controls.note_route_usage(ws, route.id, 10, 0, status="success", redis=redis)
    with pytest.raises(HTTPException) as exc:  # $1.00 reached
        await gateway_controls.check_cost_cap(db, route, ws, redis)
    assert exc.value.headers["X-Cost-Cap-Reason"] == "daily_limit_exceeded"
    db.execute.assert_not_awaited()

    # The seed expires, so Postgres re-anchors the counter within the hour.
    day_key, month_key = gateway_controls.cost_cap_counter_keys(
        ws, route.id, __import__("datetime").datetime.now(__import__("datetime").UTC)
    )
    ttl = await redis.ttl(day_key)
    assert 0 < ttl <= gateway_controls.COST_CAP_SEED_TTL_S
    assert await redis.hgetall(month_key) == {"in": "70", "out": "30"}


@needs_redis
async def test_note_route_usage_never_starts_an_unseeded_counter(redis):
    ws, route = uuid.uuid4(), uuid.uuid4()
    await gateway_controls.note_route_usage(ws, route, 10, 5, status="success", redis=redis)
    # Only the version keys move (Wave 3.5 item 13); no counter hash is created.
    keys = await redis.keys("rl:costcap:*")
    assert keys and all(k.endswith(":v") for k in keys)


# ── cd:gw-perf: guardrail events in one INSERT ─────────────────────────────────


async def test_guardrail_events_are_written_in_one_insert():
    from runledger_api.services.guardrails import evaluate_guardrails

    rules = [
        SimpleNamespace(
            id=uuid.uuid4(),
            name=f"rule-{i}",
            rule_type="builtin_filter",
            template_id="nonexistent_filter",
            severity="low",
            skip_system_messages=False,
            logic=None,
            config={},
            priority=i,
        )
        for i in range(3)
    ]
    rules_result = MagicMock()
    rules_result.scalars.return_value.all.return_value = rules
    db = AsyncMock()
    db.add = MagicMock()
    no_partners = MagicMock()
    no_partners.scalars.return_value.all.return_value = []
    db.execute = AsyncMock(side_effect=[rules_result, no_partners, MagicMock()])

    decision, results, _ = await evaluate_guardrails(
        db, uuid.uuid4(), "pre_call", texts=["hello"], workflow="support-bot"
    )
    assert decision == "allow"
    assert len(results) == 3
    db.add.assert_not_called()
    # The rule query, the partner query (Wave 5.5 #15) and one multi-row INSERT.
    assert db.execute.await_count == 3
    insert_rows = db.execute.await_args_list[2].args[1]
    assert [r["guardrail_name"] for r in insert_rows] == ["rule-0", "rule-1", "rule-2"]
    assert all(r["workflow"] == "support-bot" and r["mode"] == "pre_call" for r in insert_rows)
