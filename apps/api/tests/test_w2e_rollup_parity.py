"""Trends, Engineering and scoped top-models read from the hourly rollup (review O-16).

These tests seed provider calls on a real, migrated Postgres, run the real hourly
rollup, and check that the rollup-backed answers equal the all-raw answers. They skip
unless ``RUNLEDGER_TEST_DATABASE_URL`` points at a throwaway database (never the shared
stack: the rollup rewrites ``usage_hourly`` for the seeded hours)::

    docker run -d --name w2e-pg -e POSTGRES_USER=rl -e POSTGRES_PASSWORD=rltest \
        -e POSTGRES_DB=rl -p 127.0.0.1:55440:5432 postgres:16-alpine
    DATABASE_URL=postgresql+asyncpg://rl:rltest@127.0.0.1:55440/rl uv run alembic upgrade head
    RUNLEDGER_TEST_DATABASE_URL=postgresql+asyncpg://rl:rltest@127.0.0.1:55440/rl \
        uv run pytest tests/test_w2e_rollup_parity.py
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

PG_URL = os.getenv("RUNLEDGER_TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs a migrated Postgres (set RUNLEDGER_TEST_DATABASE_URL)"
)

TAGS = ["support", "search", None]
MODELS = [("openai", "gpt-4o-mini"), ("anthropic", "claude-haiku"), ("openai", "gpt-4o")]


@pytest.fixture
async def seeded() -> AsyncGenerator[dict[str, Any]]:
    engine = create_async_engine(PG_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tenant_id, ws_id = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    # Calls over the last 7 hours: many runs, three models, three tags (one None),
    # some errors, some without a latency, and one call without a feature-tagged run.
    async with factory() as db:
        await db.execute(
            text("INSERT INTO tenants (id, slug, name) VALUES (:id, :slug, 'parity')"),
            {"id": tenant_id, "slug": f"parity-{tenant_id.hex[:8]}"},
        )
        await db.execute(
            text("INSERT INTO workspaces (id, tenant_id, name) VALUES (:id, :t, 'parity')"),
            {"id": ws_id, "t": tenant_id},
        )
        n = 0
        for minute in range(0, 7 * 60, 7):
            run_id = uuid.uuid4()
            created = now - timedelta(minutes=minute, seconds=13)
            await db.execute(
                text(
                    "INSERT INTO agent_runs (id, workspace_id, started_at, feature_tag)"
                    " VALUES (:id, :ws, :at, :tag)"
                ),
                {"id": run_id, "ws": ws_id, "at": created, "tag": TAGS[n % 3]},
            )
            for j in range(1 + n % 2):  # some runs make two calls (distinct run counts)
                provider, model = MODELS[(n + j) % 3]
                await db.execute(
                    text(
                        "INSERT INTO provider_calls (id, run_id, workspace_id, provider, model,"
                        " status, created_at, input_tokens, output_tokens, cost_usd,"
                        " savings_usd, latency_ms, end_user_id) VALUES (:id, :run, :ws, :p, :m,"
                        " :st, :at, :inp, :out, :cost, :sav, :lat, :eu)"
                    ),
                    {
                        "id": uuid.uuid4(),
                        "run": run_id,
                        "ws": ws_id,
                        "p": provider,
                        "m": model,
                        "st": "error" if n % 11 == 0 else "success",
                        "at": created + timedelta(seconds=j),
                        "inp": 100 + n,
                        "out": 40 + j,
                        "cost": Decimal("0.0012") * (n % 5 + 1),
                        "sav": Decimal("0.0003") if n % 4 == 0 else None,
                        "lat": None if n % 6 == 0 else 200 + n * 3,
                        "eu": f"user-{n % 4}" if n % 3 else None,
                    },
                )
            n += 1
        await db.commit()

    from runledger_api.workers import metering

    def _factory() -> async_sessionmaker[AsyncSession]:
        return factory

    original = metering._make_session_factory
    metering._make_session_factory = _factory
    try:
        # Roll up every seeded hour except the current one, which stays raw (the tail).
        await metering._run_rollup_hourly(lookback_hours=8)
        async with factory() as db:
            await db.execute(
                text("DELETE FROM usage_hourly WHERE workspace_id = :ws AND hour >= :h"),
                {"ws": ws_id, "h": now.replace(minute=0, second=0, microsecond=0)},
            )
            await db.commit()
    finally:
        metering._make_session_factory = original

    async with factory() as db:
        yield {"db": db, "ws": ws_id, "tenant": tenant_id, "now": now}
    async with factory() as db:
        for table in ("usage_hourly", "provider_calls", "agent_runs"):
            await db.execute(text(f"DELETE FROM {table} WHERE workspace_id = :ws"), {"ws": ws_id})
        await db.execute(text("DELETE FROM workspaces WHERE id = :ws"), {"ws": ws_id})
        await db.execute(text("DELETE FROM tenants WHERE id = :t"), {"t": tenant_id})
        await db.commit()
    await engine.dispose()


def _window(seeded: dict[str, Any]) -> tuple[datetime, datetime]:
    # Starts mid-hour (a raw edge) and ends after now (the raw tail past the watermark).
    return seeded["now"] - timedelta(hours=6, minutes=23), seeded["now"] + timedelta(minutes=5)


async def test_rollup_actually_serves_whole_hours(seeded):
    from runledger_api.services.observe import rollup_watermark, split_rollup_windows

    t_from, t_to = _window(seeded)
    watermark = await rollup_watermark(seeded["db"], [seeded["ws"]])
    raw, rollup = split_rollup_windows(t_from, t_to, watermark)
    assert rollup is not None and rollup[1] - rollup[0] >= timedelta(hours=5)
    assert len(raw) == 2  # partial first hour + tail


@pytest.mark.parametrize("granularity", ["hourly", "daily", "weekly"])
async def test_trends_rollup_equals_raw(seeded, granularity):
    from runledger_api.routers.analytics.scoped import build_trends

    t_from, t_to = _window(seeded)
    via_rollup = await build_trends(seeded["db"], seeded["ws"], granularity, t_from, t_to)
    raw = await build_trends(
        seeded["db"], seeded["ws"], granularity, t_from, t_to, use_rollup=False
    )
    assert via_rollup.points, "seeded data should produce points"
    assert via_rollup.model_dump() == raw.model_dump()


@pytest.mark.parametrize("dimension", ["feature_tag", "model"])
async def test_engineering_breakdowns_rollup_equal_raw(seeded, dimension):
    from runledger_api.routers.analytics.explorer import engineering_breakdown

    t_from, t_to = _window(seeded)
    via_rollup = await engineering_breakdown(seeded["db"], seeded["ws"], t_from, t_to, dimension)
    raw = await engineering_breakdown(
        seeded["db"], seeded["ws"], t_from, t_to, dimension, use_rollup=False
    )
    assert len(via_rollup) == 3
    assert [r.model_dump() for r in via_rollup] == [r.model_dump() for r in raw]


async def test_scoped_top_models_rollup_equals_raw(seeded):
    from runledger_api.services.observe import usage_buckets

    t_from, t_to = _window(seeded)
    kwargs = {"workspace_ids": [seeded["ws"]], "t_from": t_from, "t_to": t_to, "group_by": "model"}
    via_rollup = await usage_buckets(seeded["db"], **kwargs)
    raw = await usage_buckets(seeded["db"], use_rollup=False, **kwargs)
    assert via_rollup == raw

    # The scoped summary's top-models list uses spend_by_model_rows (W1-E's rollup
    # reader): its totals must match the same raw truth.
    from runledger_api.services.observe import spend_by_model_rows

    rows = await spend_by_model_rows(
        seeded["db"], workspace_ids=[seeded["ws"]], t_from=t_from, t_to=t_to
    )
    assert {r.model: (r.cost_usd, r.call_count) for r in rows} == {
        model: (b.cost_usd, b.call_count) for model, b in raw.items()
    }


async def test_trends_really_read_the_rollup(seeded):
    """Changing a rollup row changes the rollup-backed answer, not the raw one."""
    from runledger_api.routers.analytics.scoped import build_trends

    t_from, t_to = _window(seeded)
    db = seeded["db"]
    rows = (
        await db.execute(
            text("SELECT count(*) FROM usage_hourly WHERE workspace_id = :ws"),
            {"ws": seeded["ws"]},
        )
    ).scalar_one()
    assert rows > 0
    await db.execute(
        text(
            "UPDATE usage_hourly SET cost_usd = cost_usd + 1 WHERE id = ("
            "SELECT id FROM usage_hourly WHERE workspace_id = :ws"
            " AND hour > :lo ORDER BY hour LIMIT 1)"
        ),
        {"ws": seeded["ws"], "lo": t_from},
    )
    via_rollup = await build_trends(db, seeded["ws"], "daily", t_from, t_to)
    raw = await build_trends(db, seeded["ws"], "daily", t_from, t_to, use_rollup=False)
    cost = {m.name: m.current for m in via_rollup.metrics}["cost_usd"]
    raw_cost = {m.name: m.current for m in raw.metrics}["cost_usd"]
    assert cost - raw_cost == Decimal(1)
    await db.rollback()
