"""W3.5-B data and lists: server-side sort/search, bulk endpoints, tenant ledger scope,
and the trigram-index expressions (review Wave 3.5 items 12, 17, 18, 19, 30).

Validation and SQL shape only (mocked DB). The behaviour against a real database is
replayed in tests/e2e (test_observe, test_power_user, test_platform).
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from runledger_api.models.events import AgentRun
from runledger_api.routers.ledger import ledger_scope
from runledger_api.routers.runs import run_id_text, run_search_clause
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "w35b_search_trgm.py"


def _sql(stmt: object) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))  # type: ignore[attr-defined]


def _migration() -> object:
    spec = importlib.util.spec_from_file_location("w35b_search_trgm", MIGRATION)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ── Item 19: index expressions match the queries ──────────────────────────────


def test_run_id_index_matches_query_expression() -> None:
    """The planner only uses an expression index when the query's expression is the same."""
    compiled = _sql(select(AgentRun.id).where(run_id_text().ilike("ab%")))
    assert "CAST(agent_runs.id AS VARCHAR)" in compiled
    exprs = {(t, e) for _n, t, e in _migration().INDEXES}  # type: ignore[attr-defined]
    assert ("agent_runs", "(CAST(id AS VARCHAR))") in exprs


def test_search_clause_covers_indexed_columns_only() -> None:
    compiled = _sql(select(AgentRun.id).where(run_search_clause("checkout")))
    for col in ("feature_tag", "session_id", "end_user_id"):
        assert f"agent_runs.{col} ILIKE" in compiled
    indexed = {e for _n, t, e in _migration().INDEXES if t == "agent_runs"}  # type: ignore[attr-defined]
    assert {"feature_tag", "session_id", "end_user_id"} <= indexed


def test_search_clause_escapes_wildcards() -> None:
    clause = run_search_clause("50%_off")
    params = clause.compile(dialect=postgresql.dialect()).params
    assert any("50\\%\\_off" in str(v) for v in params.values())


def test_migration_chain() -> None:
    mod = _migration()
    assert mod.revision == "w35b_search_trgm"  # type: ignore[attr-defined]
    assert mod.down_revision == "w35a_platform_governance"  # type: ignore[attr-defined]


# ── Item 17: server-side sort validation ──────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    [
        "/runs?sort=nope",
        "/sessions?sort=nope",
        "/analytics/request-explorer?sort=nope",
        "/settings/api-keys?sort=nope",
        "/alerts/rules?sort=nope",
    ],
)
async def test_unknown_sort_is_422(authed_client: AsyncClient, path: str) -> None:
    resp = await authed_client.get(path)
    assert resp.status_code == 422, resp.text
    assert "Unknown sort" in resp.text


@pytest.mark.asyncio
async def test_runs_cursor_with_sort_is_422(authed_client: AsyncClient) -> None:
    resp = await authed_client.get("/runs?sort=total_cost_usd&cursor=abc")
    assert resp.status_code == 422
    assert "cursor" in resp.text


@pytest.mark.asyncio
async def test_runs_cursor_with_offset_is_422(authed_client: AsyncClient) -> None:
    resp = await authed_client.get("/runs?offset=10&cursor=abc")
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_runs_bad_dir_is_422(authed_client: AsyncClient) -> None:
    resp = await authed_client.get("/runs?sort=started_at&dir=sideways")
    assert resp.status_code == 422


# ── Item 18: bulk endpoint validation and per-item results ────────────────────


@pytest.mark.asyncio
async def test_api_key_bulk_rejects_other_actions(authed_client: AsyncClient) -> None:
    resp = await authed_client.post(
        "/settings/api-keys/bulk", json={"ids": [str(uuid.uuid4())], "action": "restore"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_api_key_bulk_caps_ids(authed_client: AsyncClient) -> None:
    ids = [str(uuid.uuid4()) for _ in range(101)]
    resp = await authed_client.post("/settings/api-keys/bulk", json={"ids": ids})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_alert_bulk_unknown_ids_fail_per_item(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    empty = MagicMock()
    empty.scalars = MagicMock(return_value=iter([]))
    mock_db_session.execute = AsyncMock(return_value=empty)
    missing = str(uuid.uuid4())
    resp = await authed_client.post(
        "/alerts/rules/bulk", json={"ids": [missing], "action": "disable"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated"] == []
    assert body["failed"] == [{"id": missing, "detail": "Alert rule not found"}]


@pytest.mark.asyncio
async def test_alert_bulk_rejects_unknown_action(authed_client: AsyncClient) -> None:
    resp = await authed_client.post(
        "/alerts/rules/bulk", json={"ids": [str(uuid.uuid4())], "action": "archive"}
    )
    assert resp.status_code == 422


# ── Item 12: tenant ledger scope ──────────────────────────────────────────────


def _result(
    *,
    all_rows: list[object] | None = None,
    scalar: object = None,
    scalars: list[object] | None = None,
) -> MagicMock:
    m = MagicMock()
    m.all = MagicMock(return_value=all_rows or [])
    m.scalar_one_or_none = MagicMock(return_value=scalar)
    m.scalars = MagicMock(return_value=iter(scalars or []))
    return m


@pytest.mark.asyncio
async def test_ledger_scope_org_role_sees_every_workspace() -> None:
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(
                all_rows=[SimpleNamespace(id=ws_a, name="a"), SimpleNamespace(id=ws_b, name="b")]
            ),
            _result(scalar="org_auditor"),
        ]
    )
    user = SimpleNamespace(id=uuid.uuid4(), is_platform_admin=False)
    scope, visible = await ledger_scope(db, SimpleNamespace(tenant_id=uuid.uuid4()), user)  # type: ignore[arg-type]
    assert scope == "tenant"
    assert set(visible) == {ws_a, ws_b}


@pytest.mark.asyncio
async def test_ledger_scope_workspace_admin_sees_only_theirs() -> None:
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(
                all_rows=[SimpleNamespace(id=ws_a, name="a"), SimpleNamespace(id=ws_b, name="b")]
            ),
            _result(scalar="org_member"),
            _result(scalars=[ws_b]),
        ]
    )
    user = SimpleNamespace(id=uuid.uuid4(), is_platform_admin=False)
    scope, visible = await ledger_scope(db, SimpleNamespace(tenant_id=uuid.uuid4()), user)  # type: ignore[arg-type]
    assert scope == "workspaces"
    assert visible == {ws_b: "b"}


@pytest.mark.asyncio
async def test_ledger_scope_member_is_forbidden() -> None:
    from fastapi import HTTPException

    db = AsyncMock()
    db.execute = AsyncMock(
        side_effect=[
            _result(all_rows=[SimpleNamespace(id=uuid.uuid4(), name="a")]),
            _result(scalar="org_member"),
            _result(scalars=[]),
        ]
    )
    user = SimpleNamespace(id=uuid.uuid4(), is_platform_admin=False)
    with pytest.raises(HTTPException) as exc:
        await ledger_scope(db, SimpleNamespace(tenant_id=uuid.uuid4()), user)  # type: ignore[arg-type]
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_tenant_verify_outside_scope_is_403(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    # authed_client is a platform admin: scope = every workspace in the org (none here).
    mock_db_session.execute = AsyncMock(return_value=_result(all_rows=[]))
    resp = await authed_client.get(f"/ledger/tenant/verify/{uuid.uuid4()}/2026-11-01")
    assert resp.status_code == 403
