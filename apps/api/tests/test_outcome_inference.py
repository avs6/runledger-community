"""Outcome inference (Wave 5.5 #16): a finished run with no explicit outcome gets an
inferred one, from what it recorded; an explicit outcome replaces it."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

_DB_URL = os.environ.get("RUNLEDGER_TEST_DATABASE_URL")


@pytest.mark.asyncio
@pytest.mark.skipif(not _DB_URL, reason="RUNLEDGER_TEST_DATABASE_URL not set")
async def test_inferred_outcomes_from_run_signals() -> None:
    from runledger_api.models.events import AgentRun, ToolCall
    from runledger_api.models.guardrails import GuardrailEvent
    from runledger_api.models.outcomes import Outcome
    from runledger_api.routers.outcomes import drop_inferred
    from runledger_api.workers.outcomes import infer_outcomes_once
    from sqlalchemy import select, text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    assert _DB_URL
    engine = create_async_engine(_DB_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tenant, ws = uuid.uuid4(), uuid.uuid4()
    ended = datetime.now(UTC) - timedelta(minutes=10)
    ids = {
        name: uuid.uuid4()
        for name in ("ok", "failed", "blocked", "tool", "explicit", "recent", "running")
    }

    def run(name: str, status: str, ended_at: datetime | None = ended) -> AgentRun:
        return AgentRun(
            id=ids[name],
            workspace_id=ws,
            status=status,
            started_at=ended - timedelta(seconds=5),
            ended_at=ended_at,
            session_id=f"sess-{name}",
        )

    try:
        async with factory() as s:
            await s.execute(
                text("INSERT INTO tenants(id, slug, name) VALUES (:id, :slug, 'T')"),
                {"id": tenant, "slug": f"t-{tenant.hex[:12]}"},
            )
            await s.execute(
                text("INSERT INTO workspaces(id, tenant_id, name) VALUES (:id, :t, 'W')"),
                {"id": ws, "t": tenant},
            )
            s.add_all(
                [
                    run("ok", "succeeded"),
                    run("failed", "failed"),
                    run("blocked", "succeeded"),
                    run("tool", "succeeded"),
                    run("explicit", "succeeded"),
                    run("recent", "succeeded", datetime.now(UTC)),  # inside the grace period
                    run("running", "running", None),
                ]
            )
            await s.flush()
            s.add_all(
                [
                    GuardrailEvent(
                        workspace_id=ws,
                        guardrail_rule_id=uuid.uuid4(),
                        guardrail_name="pii",
                        mode="pre_call",
                        decision="block",
                        run_id=ids["blocked"],
                    ),
                    ToolCall(
                        run_id=ids["tool"],
                        workspace_id=ws,
                        tool_name="search",
                        tool_type="read",
                        status="Error",
                    ),
                    Outcome(
                        workspace_id=ws,
                        run_id=ids["explicit"],
                        outcome_type="resolved",
                        success=True,
                    ),
                ]
            )
            await s.commit()

        async with factory() as s:
            assert await infer_outcomes_once(s, grace_s=300, lookback_h=6) >= 4
            # A second pass changes nothing: a run gets one outcome.
            assert await infer_outcomes_once(s, grace_s=300, lookback_h=6) == 0
            await s.commit()

        async with factory() as s:
            rows = {
                o.run_id: o
                for o in (
                    await s.execute(select(Outcome).where(Outcome.workspace_id == ws))
                ).scalars()
            }
        got = {
            name: (rows[i].success, rows[i].labels.get("inferred_from"), rows[i].source)
            for name, i in ids.items()
            if i in rows
        }
        assert got == {
            "ok": (True, "run_succeeded", "inferred"),
            "failed": (False, "run_failed", "inferred"),
            "blocked": (False, "guardrail_block", "inferred"),
            "tool": (False, "tool_error", "inferred"),
            "explicit": (True, None, "explicit"),
        }
        inferred = rows[ids["ok"]]
        assert inferred.outcome_type == "run" and inferred.session_id == "sess-ok"
        assert inferred.created_at == ended  # attributed to when the run ended

        # An explicit outcome for the run replaces the inferred one.
        async with factory() as s:
            await drop_inferred(s, ws, ids["ok"])
            s.add(
                Outcome(workspace_id=ws, run_id=ids["ok"], outcome_type="resolved", success=False)
            )
            await s.commit()
            left = (
                (await s.execute(select(Outcome.source).where(Outcome.run_id == ids["ok"])))
                .scalars()
                .all()
            )
        assert left == ["explicit"]
    finally:
        async with factory() as s:
            for table in ("outcomes", "guardrail_events", "tool_calls", "agent_runs"):
                await s.execute(text(f"DELETE FROM {table} WHERE workspace_id = :w"), {"w": ws})  # noqa: S608
            await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws})
            await s.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": tenant})
            await s.commit()
        await engine.dispose()
