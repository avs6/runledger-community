"""The Kafka outbox reads a workspace's export configs once per transaction.

A gateway finalize publishes two events (request completed, route changed) in one
transaction; the second must not query again, and a later transaction must (a config
enabled in between is seen)."""

from __future__ import annotations

import os
import uuid

import pytest

pytestmark = pytest.mark.skipif(
    not os.environ.get("RUNLEDGER_TEST_DATABASE_URL"), reason="RUNLEDGER_TEST_DATABASE_URL not set"
)


async def test_configs_read_once_per_transaction() -> None:
    from runledger_api.services import kafka_export
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(os.environ["RUNLEDGER_TEST_DATABASE_URL"], poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    queries: list[str] = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _count(conn, cursor, statement, params, context, many):  # noqa: ANN001
        if "kafka_export_configs" in statement:
            queries.append(statement)

    ws = uuid.uuid4()
    try:
        async with factory() as s:
            await s.begin()
            for _ in range(2):
                await kafka_export.publish_event(
                    s, workspace_id=ws, event_type="gateway.request.completed", payload={}
                )
            assert len(queries) == 1  # the second publish used the memo
            await s.commit()
            await s.begin()
            await kafka_export.publish_event(
                s, workspace_id=ws, event_type="gateway.request.completed", payload={}
            )
            assert len(queries) == 2  # a new transaction reads again
            await s.rollback()
            await kafka_export.publish_event(
                s, workspace_id=ws, event_type="gateway.request.completed", payload={}
            )
            assert len(queries) == 3  # and after a rollback
    finally:
        await engine.dispose()
