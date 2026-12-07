"""W3.5-D lists: server-side sort and search on the remaining capability-matrix lists,
and inline API-key edit errors (review Wave 3.5 items 24 and 30).

Validation and SQL shape only (mocked DB). The behaviour against a real database is
replayed in tests/e2e (test_observe, test_governance, test_billing, test_gateway, ...).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from runledger_api.core.deps import require_audit_access, require_billing_access
from runledger_api.core.pagination import ilike_any, sort_order
from runledger_api.main import app
from runledger_api.models.gateway import GatewayRoute
from runledger_api.schemas.billing import ChargebackBreakdownItem, ChargebackReport
from sqlalchemy import select
from sqlalchemy.dialects import postgresql


def _sql(stmt: Any) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


# ── Shared helpers ────────────────────────────────────────────────────────────


def test_sort_order_default_when_no_sort() -> None:
    default = [GatewayRoute.priority.asc()]
    assert sort_order(None, "desc", {"alias": GatewayRoute.alias}, default, GatewayRoute.id) is (
        default
    )


def test_sort_order_maps_key_with_nulls_last_and_tiebreak() -> None:
    order = sort_order("alias", "desc", {"alias": GatewayRoute.alias}, [], GatewayRoute.id)
    sql = _sql(select(GatewayRoute.id).order_by(*order))
    assert "ORDER BY gateway_routes.alias DESC NULLS LAST, gateway_routes.id" in sql


def test_sort_order_unknown_key_is_422_naming_allowed() -> None:
    with pytest.raises(HTTPException) as exc:
        sort_order("password_hash", "asc", {"alias": GatewayRoute.alias}, [], GatewayRoute.id)
    assert exc.value.status_code == 422
    assert "alias" in str(exc.value.detail)


def test_ilike_any_blank_is_none_and_wildcards_escaped() -> None:
    assert ilike_any(None, GatewayRoute.alias) is None
    assert ilike_any("   ", GatewayRoute.alias) is None
    clause = ilike_any("50%_off", GatewayRoute.alias, GatewayRoute.provider)
    compiled = clause.compile(dialect=postgresql.dialect())
    assert "gateway_routes.alias ILIKE" in str(compiled)
    assert "gateway_routes.provider ILIKE" in str(compiled)
    assert any("50\\%\\_off" in str(v) for v in compiled.params.values())


# ── Item 30: every list rejects an unknown sort key and a bad direction ───────


@pytest.fixture
def extra_roles(authed_client: AsyncClient) -> Iterator[None]:
    """Audit and billing have their own role dependencies; let the test admin through."""

    async def allow() -> tuple[Any, ...]:
        return (SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4()), None, None)

    app.dependency_overrides[require_audit_access] = allow
    app.dependency_overrides[require_billing_access] = allow
    yield
    app.dependency_overrides.pop(require_audit_access, None)
    app.dependency_overrides.pop(require_billing_access, None)


LISTS = [
    "/outcomes",
    "/evaluations/scores",
    "/gateway/routes",
    "/guardrails",
    "/guardrails/events",
    "/tool-policies",
    "/analytics/monitoring/security-events",
    "/analytics/monitoring/alerts",
    "/analytics/monitoring/gateway-requests",
    "/agents",
    "/approvals",
    "/audit/events",
    "/users/all",
    "/billing/chargeback-report",
]


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LISTS)
async def test_unknown_sort_is_422(
    authed_client: AsyncClient, extra_roles: None, mock_db_session: AsyncMock, path: str
) -> None:
    resp = await authed_client.get(f"{path}?sort=nope")
    assert resp.status_code == 422, resp.text
    assert "Unknown sort" in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", LISTS)
async def test_bad_direction_is_422(
    authed_client: AsyncClient, extra_roles: None, path: str
) -> None:
    resp = await authed_client.get(f"{path}?dir=sideways")
    assert resp.status_code == 422, resp.text


@pytest.mark.asyncio
async def test_routes_sort_and_search_reach_the_query(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    count = MagicMock()
    count.scalar_one.return_value = 0
    rows = MagicMock()
    rows.scalars.return_value.all.return_value = []
    mock_db_session.execute = AsyncMock(side_effect=[count, rows])
    resp = await authed_client.get("/gateway/routes?q=gpt&sort=target_model&dir=desc&limit=5")
    assert resp.status_code == 200, resp.text
    assert resp.headers["X-Total-Count"] == "0"
    page_stmt = mock_db_session.execute.await_args_list[1].args[0]
    sql = _sql(page_stmt)
    assert "gateway_routes.target_model DESC NULLS LAST" in sql
    assert "gateway_routes.alias ILIKE" in sql


# ── Chargeback breakdown: filtered, sorted and paged in the endpoint ──────────


def _row(value: str, cost: str, allocated: bool = True, budgeted: bool = True) -> Any:
    return ChargebackBreakdownItem(
        dimension="feature_tag",
        dimension_value=value,
        cost_usd=Decimal(cost),
        pct_of_total=Decimal("0"),
        allocation_status="allocated" if allocated else "unallocated",
        coverage_status="budgeted" if budgeted else "unbudgeted",
    )


@pytest.fixture
def fake_report(monkeypatch: pytest.MonkeyPatch) -> None:
    async def build(*_a: Any, **_k: Any) -> ChargebackReport:
        return ChargebackReport(
            period="2026-11",
            dimension="feature_tag",
            total_cost_usd=Decimal("6"),
            covered_cost_usd=Decimal("3"),
            unallocated_cost_usd=Decimal("3"),
            breakdown=[
                _row("checkout", "3"),
                _row("search", "1", allocated=False),
                _row("support-bot", "2", budgeted=False),
            ],
        )

    monkeypatch.setattr("runledger_api.routers.billing.build_chargeback_report", build)


@pytest.mark.asyncio
async def test_chargeback_breakdown_sort_search_exceptions(
    authed_client: AsyncClient, extra_roles: None, fake_report: None
) -> None:
    resp = await authed_client.get("/billing/chargeback-report?sort=cost_usd&dir=asc")
    assert resp.status_code == 200, resp.text
    values = [r["dimension_value"] for r in resp.json()["items"][0]["breakdown"]]
    assert values == ["search", "support-bot", "checkout"]
    assert resp.headers["X-Total-Count"] == "3"

    resp = await authed_client.get("/billing/chargeback-report?exceptions_only=true")
    values = [r["dimension_value"] for r in resp.json()["items"][0]["breakdown"]]
    assert sorted(values) == ["search", "support-bot"]
    # Totals still cover the whole month.
    assert resp.json()["items"][0]["total_cost_usd"] == "6"

    resp = await authed_client.get("/billing/chargeback-report?q=SUPP&limit=1")
    body = resp.json()["items"][0]["breakdown"]
    assert [r["dimension_value"] for r in body] == ["support-bot"]
    assert resp.headers["X-Total-Count"] == "1"


# ── Item 24: an over-long API key name is a field error, not a database error ─


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["name", "owner_reference"])
async def test_api_key_update_long_field_is_422_on_that_field(
    authed_client: AsyncClient, field: str
) -> None:
    resp = await authed_client.put(f"/settings/api-keys/{uuid.uuid4()}", json={field: "x" * 256})
    assert resp.status_code == 422, resp.text
    locs = [d["loc"] for d in resp.json()["detail"]]
    assert ["body", field] in locs


@pytest.mark.asyncio
async def test_api_key_create_long_name_is_422(authed_client: AsyncClient) -> None:
    resp = await authed_client.post("/settings/api-keys", json={"name": "x" * 256})
    assert resp.status_code == 422, resp.text
    assert ["body", "name"] in [d["loc"] for d in resp.json()["detail"]]
