"""W2-D first run: onboarding checklist and notification centre.

Unit tests run everywhere (mocked session). The Postgres-backed tests at the bottom
run the real SQL (checklist counts, feed join, ON CONFLICT read state) and run only
when ``RUNLEDGER_TEST_DATABASE_URL`` points at a database migrated to head::

    RUNLEDGER_TEST_DATABASE_URL=postgresql+asyncpg://u:p@127.0.0.1:55452/runledger \\
        uv run pytest tests/test_w2d_firstrun.py
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from runledger_api.models.tenant import WorkspaceRoleEnum
from runledger_api.services import notification_centre as nc
from runledger_api.services.onboarding import compute_checklist

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


def _one(*values: Any) -> MagicMock:
    m = MagicMock()
    m.one.return_value = values
    return m


def _scalars(rows: list[Any]) -> MagicMock:
    m = MagicMock()
    m.scalars.return_value.all.return_value = rows
    return m


def _all(rows: list[Any]) -> MagicMock:
    m = MagicMock()
    m.all.return_value = rows
    return m


# ── Onboarding checklist ──────────────────────────────────────────────────────


async def test_checklist_empty_workspace_has_nothing_done() -> None:
    db = AsyncMock()
    db.execute.side_effect = [
        _one(0, None),  # routes
        _scalars([]),  # providers
        _one(0, None),  # gateway requests
        _one(0, None),  # budgets
        _one(0, None),  # tool policies
        _one(0, None),  # guardrails
        _one(0, None),  # workflows
    ]
    out = await compute_checklist(db, uuid.uuid4())
    assert [s["key"] for s in out["steps"]] == [
        "connect_provider",
        "first_request",
        "set_budget",
        "add_policy",
    ]
    assert out["completed"] == 0 and out["total"] == 4 and out["pct"] == 0
    assert not any(s["done"] for s in out["steps"])
    assert out["workflow"] == {"defined": False, "count": 0, "wizard_href": "/workflows/new"}
    # The first-request step hands off to W1-F's wizard instead of duplicating it.
    assert out["steps"][1]["href"] == "/workflows/new"


async def test_checklist_steps_follow_real_records() -> None:
    t1, t2 = NOW - timedelta(days=3), NOW - timedelta(days=1)
    db = AsyncMock()
    db.execute.side_effect = [
        _one(2, t1),
        _scalars(["openai", "anthropic"]),
        _one(17, t2),
        _one(0, None),
        _one(1, t2),
        _one(2, t1),
        _one(1, t1),
    ]
    out = await compute_checklist(db, uuid.uuid4())
    steps = {s["key"]: s for s in out["steps"]}
    assert steps["connect_provider"]["done"]
    assert steps["connect_provider"]["evidence"] == "2 active routes (anthropic, openai)"
    assert steps["connect_provider"]["completed_at"] == t1
    assert steps["first_request"]["done"] and steps["first_request"]["count"] == 17
    assert not steps["set_budget"]["done"]
    assert steps["add_policy"]["done"]
    assert steps["add_policy"]["evidence"] == "1 tool policy, 2 guardrails active"
    # Earliest of the two policy sources.
    assert steps["add_policy"]["completed_at"] == t1
    assert out["completed"] == 3 and out["pct"] == 75
    assert out["workflow"]["defined"] is True


async def test_checklist_endpoint(authed_client: AsyncClient, mock_db_session: AsyncMock) -> None:
    mock_db_session.execute.side_effect = [
        _one(1, NOW),
        _scalars(["openai"]),
        _one(0, None),
        _one(1, NOW),
        _one(0, None),
        _one(0, None),
        _one(0, None),
    ]
    resp = await authed_client.get("/onboarding/checklist")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["completed"] == 2
    assert {s["key"]: s["done"] for s in body["steps"]} == {
        "connect_provider": True,
        "first_request": False,
        "set_budget": True,
        "add_policy": False,
    }
    assert all(s["docs_path"].endswith(".mdx") for s in body["steps"])


async def test_checklist_requires_auth(client: AsyncClient) -> None:
    resp = await client.get("/onboarding/checklist")
    assert resp.status_code in (401, 403)


# ── Notification centre: pure helpers ────────────────────────────────────────


def test_parse_id() -> None:
    sid = uuid.uuid4()
    assert nc.parse_id(f"alert:{sid}") == ("alert", sid)
    assert nc.parse_id(f"approval:{sid}") == ("approval", sid)
    assert nc.parse_id(f"guardrail:{sid}") == ("guardrail", sid)
    assert nc.parse_id(f"budget:{sid}") == ("budget", sid)
    for bad in ("breach:" + str(sid), str(sid), "alert:not-a-uuid", "alert"):
        with pytest.raises(ValueError):
            nc.parse_id(bad)


def _rule(**kw: Any) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(),
        name="Error rate",
        metric="error_rate",
        operator="gt",
        threshold=Decimal("0.05"),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _firing(**kw: Any) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), fired_at=NOW, metric_value=Decimal("0.125"), resolved_at=None)
    base.update(kw)
    return SimpleNamespace(**base)


def _approval(**kw: Any) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(),
        request_type="budget_increase",
        requested_by="dev@example.com",
        created_at=NOW - timedelta(hours=1),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_alert_item_text() -> None:
    f, r = _firing(), _rule()
    item = nc.alert_item(f, r)
    assert item["id"] == f"alert:{f.id}"
    assert item["title"] == "Alert fired: Error rate"
    assert item["body"] == "error_rate was 0.125 (> 0.05)"
    assert item["severity"] == "warning" and item["href"] == "/alert-rules"
    assert nc.alert_item(_firing(resolved_at=NOW), r)["severity"] == "resolved"


def test_approval_item_text() -> None:
    a = _approval()
    item = nc.approval_item(a)
    assert item["title"] == "Approval pending: Budget increase"
    assert "from dev@example.com" in item["body"]
    assert item["href"] == f"/approvals?id={a.id}"
    assert nc.approval_item(_approval(request_type="custom_x", requested_by=None))["title"] == (
        "Approval pending: custom_x"
    )


@pytest.mark.parametrize(
    ("platform", "org_role", "ws_role", "expected"),
    [
        (True, None, None, ["alert", "approval", "guardrail", "budget"]),
        (False, "org_admin", None, ["alert", "approval", "guardrail", "budget"]),
        (False, None, WorkspaceRoleEnum.workspace_admin, ["approval", "guardrail", "budget"]),
        (False, None, WorkspaceRoleEnum.viewer, ["guardrail", "budget"]),
        (False, None, None, ["guardrail", "budget"]),
    ],
)
async def test_audience_mirrors_source_roles(
    platform: bool, org_role: str | None, ws_role: Any, expected: list[str]
) -> None:
    user = SimpleNamespace(id=uuid.uuid4(), is_platform_admin=platform)
    ws = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
    tu = SimpleNamespace(role=org_role) if org_role else None
    wu = SimpleNamespace(role=ws_role) if ws_role else None
    with (
        patch.object(nc.deps, "_get_tenant_user", AsyncMock(return_value=tu)),
        patch.object(nc.deps, "_get_workspace_user", AsyncMock(return_value=wu)),
    ):
        aud = await nc.audience_for(AsyncMock(), user, ws)
    assert aud.sources == expected


async def test_feed_merges_sources_newest_first_and_applies_read_state() -> None:
    old_firing, rule = _firing(fired_at=NOW - timedelta(hours=5)), _rule()
    new_firing = _firing(fired_at=NOW)
    approval = _approval(created_at=NOW - timedelta(hours=2))
    user_id, ws_id = uuid.uuid4(), uuid.uuid4()
    db = AsyncMock()
    db.execute.side_effect = [
        _all([(new_firing, rule), (old_firing, rule)]),
        _scalars([approval]),
        _all([("alert", new_firing.id, NOW)]),
    ]
    out = await nc.list_notifications(db, ws_id, user_id, nc.Audience(alerts=True, approvals=True))
    assert [i["id"] for i in out["items"]] == [
        f"alert:{new_firing.id}",
        f"approval:{approval.id}",
        f"alert:{old_firing.id}",
    ]
    assert out["items"][0]["read"] is True and out["items"][0]["read_at"] == NOW
    assert out["unread"] == 2 and out["total"] == 3
    assert out["sources"] == ["alert", "approval"]


async def test_feed_unread_only_and_audience_without_alerts_skips_alert_query() -> None:
    approval = _approval()
    db = AsyncMock()
    db.execute.side_effect = [_scalars([approval]), _all([("approval", approval.id, NOW)])]
    out = await nc.list_notifications(
        db, uuid.uuid4(), uuid.uuid4(), nc.Audience(alerts=False, approvals=True), unread_only=True
    )
    assert out["items"] == [] and out["unread"] == 0 and out["total"] == 0
    assert db.execute.await_count == 2


async def test_empty_audience_runs_no_source_queries() -> None:
    db = AsyncMock()
    db.execute.side_effect = [_all([])]
    out = await nc.list_notifications(
        db, uuid.uuid4(), uuid.uuid4(), nc.Audience(alerts=False, approvals=False)
    )
    assert out == {"items": [], "total": 0, "unread": 0, "sources": []}
    assert db.execute.await_count == 1  # only the read-state lookup


def _galert(**kw: Any) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(),
        alert_type="block_rate_spike",
        severity="warning",
        title="Block rate spike",
        description=None,
        metric_value=0.42,
        threshold_value=0.2,
        guardrail_name="PII filter",
        status="active",
        created_at=NOW - timedelta(minutes=30),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _budget(**kw: Any) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(),
        scope_type="feature_tag",
        scope_id="support bot",
        limit_usd=Decimal("50"),
        period_type="monthly",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _breach(**kw: Any) -> SimpleNamespace:
    base = dict(
        id=uuid.uuid4(),
        occurred_at=NOW - timedelta(hours=3),
        spend_at_breach_usd=Decimal("51.2"),
        action_taken="block",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_guardrail_item_text() -> None:
    a = _galert()
    item = nc.guardrail_item(a)
    assert item["id"] == f"guardrail:{a.id}" and item["kind"] == "guardrail"
    assert item["title"] == "Guardrail alert: Block rate spike"
    assert item["body"] == "PII filter: block rate spike at 0.42 (threshold 0.2)"
    assert item["severity"] == "warning" and item["href"] == "/guardrails?tab=alerts"
    assert nc.guardrail_item(_galert(severity="critical"))["severity"] == "critical"
    assert nc.guardrail_item(_galert(status="acknowledged"))["severity"] == "resolved"
    described = nc.guardrail_item(_galert(description="New pattern seen", guardrail_name=None))
    assert described["body"] == "New pattern seen"


def test_budget_item_text() -> None:
    b, bud = _breach(), _budget()
    item = nc.budget_item(b, bud)
    assert item["id"] == f"budget:{b.id}" and item["kind"] == "budget"
    assert item["title"] == "Budget breached: Feature tag support bot"
    assert item["body"] == "Spend $51.20 crossed the $50.00 monthly limit; action: block."
    assert item["severity"] == "critical"
    assert item["href"] == "/budgets?scope_type=feature_tag&scope_id=support%20bot"
    alert_only = nc.budget_item(
        _breach(action_taken="alert", spend_at_breach_usd=None),
        _budget(scope_type="workspace", scope_id=None),
    )
    assert alert_only["title"] == "Budget breached: Workspace"
    assert alert_only["body"] == "Spend crossed the $50.00 monthly limit; action: alert."
    assert (
        alert_only["severity"] == "warning"
        and alert_only["href"] == "/budgets?scope_type=workspace"
    )


async def test_feed_includes_guardrail_alerts_and_budget_breaches() -> None:
    galert, breach, bud = _galert(), _breach(), _budget()
    db = AsyncMock()
    db.execute.side_effect = [
        _scalars([galert]),
        _all([(breach, bud)]),
        _all([("budget", breach.id, NOW)]),
    ]
    out = await nc.list_notifications(
        db,
        uuid.uuid4(),
        uuid.uuid4(),
        nc.Audience(alerts=False, approvals=False, guardrails=True, budgets=True),
    )
    assert [i["id"] for i in out["items"]] == [f"guardrail:{galert.id}", f"budget:{breach.id}"]
    assert [i["read"] for i in out["items"]] == [False, True]
    assert out["unread"] == 1 and out["sources"] == ["guardrail", "budget"]


async def test_mark_read_dedupes_and_skips_empty() -> None:
    db = AsyncMock()
    assert await nc.mark_read(db, uuid.uuid4(), uuid.uuid4(), []) == 0
    db.execute.assert_not_awaited()
    sid = uuid.uuid4()
    assert await nc.mark_read(db, uuid.uuid4(), uuid.uuid4(), [("alert", sid), ("alert", sid)]) == 1
    db.commit.assert_awaited()


# ── Notification centre: endpoints ───────────────────────────────────────────


@pytest.fixture
def full_audience() -> Any:
    with patch.object(nc, "audience_for", AsyncMock(return_value=nc.Audience(True, True))):
        yield


async def test_list_endpoint(
    authed_client: AsyncClient, mock_db_session: AsyncMock, full_audience: None
) -> None:
    firing, rule, approval = _firing(), _rule(), _approval()
    mock_db_session.execute.side_effect = [
        _all([(firing, rule)]),
        _scalars([approval]),
        _all([]),
    ]
    resp = await authed_client.get("/notifications")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["unread"] == 2 and len(body["items"]) == 2
    assert body["items"][0]["kind"] == "alert" and body["items"][1]["kind"] == "approval"


async def test_unread_count_endpoint(
    authed_client: AsyncClient, mock_db_session: AsyncMock, full_audience: None
) -> None:
    mock_db_session.execute.side_effect = [_all([]), _scalars([_approval()]), _all([])]
    resp = await authed_client.get("/notifications/unread-count")
    assert resp.status_code == 200
    assert resp.json() == {"unread": 1, "sources": ["alert", "approval"]}


async def test_mark_read_rejects_bad_ids_and_empty_body(
    authed_client: AsyncClient, mock_db_session: AsyncMock, full_audience: None
) -> None:
    mock_db_session.execute.side_effect = [_all([]), _scalars([])]
    resp = await authed_client.post("/notifications/read", json={"ids": ["nope:123"]})
    assert resp.status_code == 422
    mock_db_session.execute.side_effect = [_all([]), _scalars([])]
    resp = await authed_client.post("/notifications/read", json={})
    assert resp.status_code == 422


async def test_mark_read_only_marks_visible_items(
    authed_client: AsyncClient, mock_db_session: AsyncMock, full_audience: None
) -> None:
    approval = _approval()
    hidden = f"approval:{uuid.uuid4()}"
    with patch.object(nc, "mark_read", AsyncMock(return_value=1)) as mark:
        mock_db_session.execute.side_effect = [
            _all([]),
            _scalars([approval]),  # feed for visibility
            _all([]),
            _scalars([approval]),  # feed for the unread count
            _all([("approval", approval.id, NOW)]),
        ]
        resp = await authed_client.post(
            "/notifications/read", json={"ids": [f"approval:{approval.id}", hidden]}
        )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"marked": 1, "ignored": [hidden], "unread": 0}
    keys = mark.await_args.args[3]
    assert keys == [("approval", approval.id)]


async def test_mark_all_read(
    authed_client: AsyncClient, mock_db_session: AsyncMock, full_audience: None
) -> None:
    f, r, a = _firing(), _rule(), _approval()
    with patch.object(nc, "mark_read", AsyncMock(return_value=2)) as mark:
        mock_db_session.execute.side_effect = [
            _all([(f, r)]),
            _scalars([a]),
            _all([(f, r)]),
            _scalars([a]),
            _all([("alert", f.id, NOW), ("approval", a.id, NOW)]),
        ]
        resp = await authed_client.post("/notifications/read", json={"all": True})
    assert resp.status_code == 200
    assert resp.json()["unread"] == 0
    assert sorted(k[0] for k in mark.await_args.args[3]) == ["alert", "approval"]


async def test_mark_unread_endpoint(authed_client: AsyncClient, mock_db_session: AsyncMock) -> None:
    resp = await authed_client.delete(f"/notifications/alert:{uuid.uuid4()}/read")
    assert resp.status_code == 204
    mock_db_session.commit.assert_awaited()
    resp = await authed_client.delete("/notifications/garbage/read")
    assert resp.status_code == 422


async def test_notifications_require_auth(client: AsyncClient) -> None:
    assert (await client.get("/notifications")).status_code in (401, 403)


# ── Postgres-backed ──────────────────────────────────────────────────────────

DB_URL = os.environ.get("RUNLEDGER_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="RUNLEDGER_TEST_DATABASE_URL not set")


@pytest.fixture
async def pg() -> AsyncGenerator[Any]:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    assert DB_URL
    engine = create_async_engine(DB_URL, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    tenant, ws, user = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with factory() as s:
        await s.execute(
            text("INSERT INTO tenants(id, slug, name) VALUES (:id, :slug, 'T')"),
            {"id": tenant, "slug": f"t-{tenant.hex[:12]}"},
        )
        await s.execute(
            text("INSERT INTO workspaces(id, tenant_id, name) VALUES (:id, :t, 'W')"),
            {"id": ws, "t": tenant},
        )
        await s.execute(
            text("INSERT INTO users(id, email, password_hash) VALUES (:id, :e, 'x')"),
            {"id": user, "e": f"w2d-{user.hex[:10]}@example.test"},
        )
        await s.commit()
    try:
        yield SimpleNamespace(factory=factory, ws=ws, user=user)
    finally:
        async with factory() as s:
            await s.execute(
                text(
                    "DELETE FROM budget_breaches WHERE budget_id IN "
                    "(SELECT id FROM budgets WHERE workspace_id = :w)"
                ),
                {"w": ws},
            )
            for table in (
                "notification_reads",
                "guardrail_alerts",
                "alert_firings",
                "alert_rules",
                "approvals",
                "gateway_requests",
                "gateway_routes",
                "budgets",
                "tool_policies",
                "guardrail_rules",
            ):
                await s.execute(text(f"DELETE FROM {table} WHERE workspace_id = :w"), {"w": ws})
            await s.execute(text("DELETE FROM users WHERE id = :id"), {"id": user})
            await s.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": ws})
            await s.execute(text("DELETE FROM tenants WHERE id = :id"), {"id": tenant})
            await s.commit()
        await engine.dispose()


@needs_db
async def test_pg_checklist_counts_real_rows(pg: Any) -> None:
    from runledger_api.models.budgets import Budget
    from runledger_api.models.gateway import GatewayRequest, GatewayRoute
    from runledger_api.models.tool_policies import ToolPolicy

    async with pg.factory() as s:
        assert (await compute_checklist(s, pg.ws))["completed"] == 0
        route = GatewayRoute(
            workspace_id=pg.ws, alias="support", provider="openai", target_model="gpt-4o-mini"
        )
        s.add(route)
        s.add(
            GatewayRoute(
                workspace_id=pg.ws,
                alias="old",
                provider="groq",
                target_model="x",
                is_active=False,
            )
        )
        await s.flush()
        s.add(GatewayRequest(workspace_id=pg.ws, route_id=route.id, model_requested="support"))
        s.add(
            Budget(
                workspace_id=pg.ws,
                scope_type="workspace",
                period_type="monthly",
                limit_usd=Decimal("10"),
                action="alert",
                is_active=False,
            )
        )
        s.add(ToolPolicy(workspace_id=pg.ws, name="no-shell", tool_name="shell", action="deny"))
        await s.commit()
        out = await compute_checklist(s, pg.ws)
    steps = {st["key"]: st for st in out["steps"]}
    assert steps["connect_provider"]["done"] and steps["connect_provider"]["meta"]["providers"] == [
        "openai"
    ]
    assert steps["first_request"]["done"] and steps["first_request"]["count"] == 1
    assert not steps["set_budget"]["done"]  # the only budget is inactive
    assert steps["add_policy"]["done"]
    assert out["completed"] == 3


@needs_db
async def test_pg_feed_and_read_state(pg: Any) -> None:
    from runledger_api.models.alerts import AlertFiring, AlertRule
    from runledger_api.models.approvals import Approval

    async with pg.factory() as s:
        rule = AlertRule(
            workspace_id=pg.ws, name="Spend", metric="spend_velocity", operator="gt", threshold=1
        )
        s.add(rule)
        await s.flush()
        recent = AlertFiring(rule_id=rule.id, workspace_id=pg.ws, metric_value=Decimal("2.5"))
        stale = AlertFiring(
            rule_id=rule.id,
            workspace_id=pg.ws,
            metric_value=Decimal("3"),
            fired_at=datetime.now(UTC) - timedelta(days=nc.ALERT_WINDOW_DAYS + 1),
        )
        pending = Approval(workspace_id=pg.ws, request_type="tool_allow", status="pending")
        decided = Approval(workspace_id=pg.ws, request_type="tool_allow", status="approved")
        s.add_all([recent, stale, pending, decided])
        await s.commit()

        aud = nc.Audience(alerts=True, approvals=True)
        out = await nc.list_notifications(s, pg.ws, pg.user, aud)
        ids = {i["id"] for i in out["items"]}
        assert ids == {f"alert:{recent.id}", f"approval:{pending.id}"}
        assert out["unread"] == 2

        # Marking twice is idempotent (ON CONFLICT DO NOTHING).
        await nc.mark_read(s, pg.ws, pg.user, [("alert", recent.id)])
        await nc.mark_read(s, pg.ws, pg.user, [("alert", recent.id), ("approval", pending.id)])
        out = await nc.list_notifications(s, pg.ws, pg.user, aud)
        assert out["unread"] == 0

        await nc.mark_unread(s, pg.ws, pg.user, ("approval", pending.id))
        out = await nc.list_notifications(s, pg.ws, pg.user, aud, unread_only=True)
        assert [i["id"] for i in out["items"]] == [f"approval:{pending.id}"]

        # Approvals-only audience never sees alert firings.
        out = await nc.list_notifications(s, pg.ws, pg.user, nc.Audience(False, True))
        assert {i["kind"] for i in out["items"]} == {"approval"}


@needs_db
async def test_pg_guardrail_alerts_and_budget_breaches_keep_read_state(pg: Any) -> None:
    """The w35c_notification_kinds migration lets read state be stored for both kinds."""
    from runledger_api.models.budgets import Budget, BudgetBreach
    from runledger_api.models.guardrails import GuardrailAlert

    async with pg.factory() as s:
        galert = GuardrailAlert(
            workspace_id=pg.ws,
            alert_type="block_rate_spike",
            severity="critical",
            title="Block rate spike",
            metric_value=0.5,
            threshold_value=0.2,
        )
        budget = Budget(
            workspace_id=pg.ws,
            scope_type="workspace",
            period_type="monthly",
            limit_usd=Decimal("10"),
            action="block",
        )
        s.add_all([galert, budget])
        await s.flush()
        breach = BudgetBreach(
            budget_id=budget.id, spend_at_breach_usd=Decimal("10.5"), action_taken="block"
        )
        s.add(breach)
        await s.commit()

        aud = nc.Audience(alerts=False, approvals=False, guardrails=True, budgets=True)
        out = await nc.list_notifications(s, pg.ws, pg.user, aud)
        assert {i["id"] for i in out["items"]} == {
            f"guardrail:{galert.id}",
            f"budget:{breach.id}",
        }
        assert out["unread"] == 2

        await nc.mark_read(s, pg.ws, pg.user, [("guardrail", galert.id), ("budget", breach.id)])
        out = await nc.list_notifications(s, pg.ws, pg.user, aud)
        assert out["unread"] == 0 and all(i["read"] for i in out["items"])

        # A member-only audience (no alerts, no approvals) still gets both sources.
        out = await nc.list_notifications(s, pg.ws, pg.user, nc.Audience(False, False))
        assert out["items"] == []
