"""Refreshable dashboard sessions (review P-06).

Unit tests run everywhere; the end-to-end session test needs a migrated throwaway
Postgres (``RUNLEDGER_TEST_DATABASE_URL``), see tests/test_w2e_rollup_parity.py.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from runledger_api.services import sessions as sess

PG_URL = os.getenv("RUNLEDGER_TEST_DATABASE_URL", "")


async def test_refresh_rejects_tokens_that_are_not_refresh_tokens():
    from unittest.mock import AsyncMock

    db = AsyncMock()
    with pytest.raises(sess.SessionRefreshError):
        await sess.refresh_dashboard_session(db, "rl_test_an-access-key-is-not-a-refresh-token")
    with pytest.raises(sess.SessionRefreshError):
        await sess.refresh_dashboard_session(db, "")
    db.execute.assert_not_awaited()


def test_access_expiry_is_short_and_never_outlives_the_session(monkeypatch):
    monkeypatch.setattr(sess.settings, "session_access_ttl_minutes", 15)
    now = datetime.now(UTC)
    assert sess._access_expiry(now, now + timedelta(days=7)) == now + timedelta(minutes=15)
    end = now + timedelta(minutes=3)
    assert sess._access_expiry(now, end) == end


@pytest.mark.skipif(not PG_URL, reason="needs a migrated Postgres (RUNLEDGER_TEST_DATABASE_URL)")
async def test_session_lifecycle_on_postgres():
    from runledger_api.models.tenant import (
        ApiKey,
        Tenant,
        User,
        Workspace,
        WorkspaceRoleEnum,
        WorkspaceUser,
    )
    from runledger_api.services.auth import verify_api_key
    from sqlalchemy import delete
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(PG_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    async with factory() as db:
        tenant = Tenant(id=uuid.uuid4(), slug=f"p06-{suffix}", name="p06")
        ws = Workspace(id=uuid.uuid4(), tenant_id=tenant.id, name="p06")
        user = User(
            id=uuid.uuid4(),
            email=f"p06-{suffix}@example.test",
            password_hash="x",
            is_active=True,
            email_verified=True,
        )
        db.add_all([tenant, ws, user])
        await db.flush()
        db.add(
            WorkspaceUser(
                workspace_id=ws.id, user_id=user.id, role=WorkspaceRoleEnum.workspace_admin
            )
        )
        await db.commit()
        ws_id, user_id, tenant_id = ws.id, user.id, tenant.id
        try:
            issued = await sess.create_dashboard_session(db, user=user, workspace=ws)
            await db.commit()
            assert issued.refresh_token and issued.refresh_token.startswith("rl_refresh_")
            assert issued.access_expires_at - datetime.now(UTC) <= timedelta(minutes=16)
            # The refresh token is not a bearer credential.
            assert await verify_api_key(issued.refresh_token, db) is None
            assert (await verify_api_key(issued.access_key, db)).id == issued.key.id

            # Refresh mints a new short-lived child; the first key keeps working until
            # its own expiry (concurrent refreshes don't knock each other out).
            child = await sess.refresh_dashboard_session(db, issued.refresh_token)
            await db.commit()
            assert child.refresh_token is None
            assert child.key.session_parent_id == issued.key.id
            assert (await verify_api_key(child.access_key, db)).id == child.key.id
            assert (await verify_api_key(issued.access_key, db)) is not None

            # An expired access key stops working; the session refreshes on.
            child.key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()
            assert await verify_api_key(child.access_key, db) is None
            again = await sess.refresh_dashboard_session(db, issued.refresh_token)
            await db.commit()

            # Logout (from any key of the session) revokes the whole family.
            await sess.revoke_session_family(db, again.key)
            await db.commit()
            assert await verify_api_key(issued.access_key, db) is None
            assert await verify_api_key(again.access_key, db) is None
            with pytest.raises(sess.SessionRefreshError):
                await sess.refresh_dashboard_session(db, issued.refresh_token)

            # A user who loses access can't refresh either.
            second = await sess.create_dashboard_session(db, user=user, workspace=ws)
            user.is_active = False
            await db.commit()
            with pytest.raises(sess.SessionRefreshError):
                await sess.refresh_dashboard_session(db, second.refresh_token or "")
        finally:
            await db.rollback()
            await db.execute(delete(ApiKey).where(ApiKey.workspace_id == ws_id))
            await db.execute(delete(WorkspaceUser).where(WorkspaceUser.workspace_id == ws_id))
            await db.execute(delete(Workspace).where(Workspace.id == ws_id))
            await db.execute(delete(User).where(User.id == user_id))
            await db.execute(delete(Tenant).where(Tenant.id == tenant_id))
            await db.commit()
    await engine.dispose()
