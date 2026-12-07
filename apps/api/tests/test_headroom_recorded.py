"""W4-C: recorded Headroom savings (FinOps, request list/explorer) and the route preview.

The gateway_requests Headroom columns are W4-A's; here they are stood in by loose
SQL columns (``col`` patched) so the read side can be tested before that migration lands.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient
from runledger_api.routers.analytics.explorer import _headroom_fields
from runledger_api.schemas.gateway import GatewayRequestResponse
from runledger_api.services import headroom_recorded as hr
from sqlalchemy import column
from sqlalchemy.dialects import postgresql

NOW = datetime.now(UTC)


def _fake_columns() -> Any:
    return patch.object(hr, "col", side_effect=lambda name: column(f"headroom_{name}"))


def _sql(stmt: Any) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


# ── serialisation ───────────────────────────────────────────────────────────────


def _request_row(**extra: Any) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        route_id=None,
        model_requested="chat",
        model_used="gpt-x",
        cache_hit=False,
        input_tokens=900,
        output_tokens=50,
        latency_ms=420,
        status="success",
        decision_reason="priority",
        created_at=NOW,
        **extra,
    )


def test_request_response_without_headroom_columns() -> None:
    out = GatewayRequestResponse.model_validate(_request_row())
    assert out.headroom_status is None and out.headroom_tokens_saved is None


def test_request_response_with_headroom_columns() -> None:
    out = GatewayRequestResponse.model_validate(
        _request_row(
            headroom_status="applied",
            headroom_reason=None,
            headroom_mode="token",
            headroom_tokens_before=1500,
            headroom_tokens_after=900,
            headroom_tokens_saved=600,
            headroom_cost_saved_usd=Decimal("0.0018"),
        )
    )
    body = out.model_dump(mode="json")
    assert body["headroom_status"] == "applied"
    assert body["headroom_mode"] == "token"
    assert body["headroom_tokens_saved"] == 600
    assert body["headroom_cost_saved_usd"] == "0.0018"


# ── FinOps recorded savings ─────────────────────────────────────────────────────


async def test_recorded_savings_empty_before_columns_exist() -> None:
    db = AsyncMock()
    with patch.object(hr, "available", return_value=False):
        out = await hr.recorded_savings(db, uuid.uuid4(), NOW - timedelta(days=1), NOW)
    assert out.basis == "recorded" and out.tokens_saved == 0 and out.by_mode == []
    db.execute.assert_not_called()


async def test_recorded_savings_aggregates_recorded_columns() -> None:
    totals = SimpleNamespace(
        before=10_000,
        after=6_500,
        saved=3_500,
        cost=Decimal("0.0105"),
        applied=7,
        skipped=2,
        failed_open=1,
    )
    by_mode = [
        SimpleNamespace(mode="token", n=5, saved=3000, cost=Decimal("0.009")),
        SimpleNamespace(mode="cache", n=2, saved=500, cost=Decimal("0.0015")),
    ]
    timeline = [SimpleNamespace(day=NOW.date(), saved=3500, cost=Decimal("0.0105"))]
    r1, r2, r3 = MagicMock(), MagicMock(), MagicMock()
    r1.one.return_value = totals
    r2.all.return_value = by_mode
    r3.all.return_value = timeline
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=[r1, r2, r3])
    with patch.object(hr, "available", return_value=True), _fake_columns():
        out = await hr.recorded_savings(
            db, uuid.uuid4(), NOW - timedelta(days=7), NOW, api_key_id=uuid.uuid4()
        )
    assert out.tokens_before == 10_000 and out.tokens_after == 6_500
    assert out.tokens_saved == 3_500 and out.cost_saved_usd == Decimal("0.0105")
    assert (out.requests_applied, out.requests_skipped, out.requests_failed_open) == (7, 2, 1)
    assert [m.mode for m in out.by_mode] == ["token", "cache"]
    assert out.timeline[0].tokens_saved == 3500
    first_sql = _sql(db.execute.await_args_list[0].args[0])
    assert "headroom_tokens_saved" in first_sql and "FILTER" in first_sql
    assert "api_key_id" in first_sql


# ── request explorer ────────────────────────────────────────────────────────────


def test_run_summary_subquery_none_before_columns() -> None:
    with patch.object(hr, "available", return_value=False):
        assert hr.run_summary_subquery(uuid.uuid4()) is None


def test_run_summary_subquery_ranks_status() -> None:
    with patch.object(hr, "available", return_value=True), _fake_columns():
        sub = hr.run_summary_subquery(uuid.uuid4())
    sql = _sql(sub.select())
    assert "GROUP BY gateway_requests.run_id" in sql
    assert "CASE WHEN" in sql
    assert hr.status_from_rank(3) == "applied"
    assert hr.status_from_rank(2) == "failed_open"
    assert hr.status_from_rank(1) == "skipped"
    assert hr.status_from_rank(None) is None
    assert hr.STATUS_TO_RANK["applied"] == 3


def test_explorer_row_fields() -> None:
    row = SimpleNamespace(
        hr_rank=3,
        hr_mode="cache",
        hr_reason=None,
        hr_tokens_saved=420,
        hr_cost_saved_usd=Decimal("0.001"),
    )
    assert _headroom_fields(row, hr) == {
        "headroom_status": "applied",
        "headroom_mode": "cache",
        "headroom_reason": None,
        "headroom_tokens_saved": 420,
        "headroom_cost_saved_usd": Decimal("0.001"),
    }
    assert _headroom_fields(SimpleNamespace(), hr) == {}


@pytest.mark.parametrize(
    "path",
    [
        "/analytics/request-explorer?headroom=sometimes",
        "/gateway/requests?headroom_status=maybe",
        "/gateway/requests?sort=cost_usd",
    ],
)
async def test_bad_headroom_query_is_422(authed_client: AsyncClient, path: str) -> None:
    resp = await authed_client.get(path)
    assert resp.status_code == 422, resp.text


# ── route preview on a sample request ───────────────────────────────────────────


async def test_preview_disabled_is_skipped_without_calling_compiler() -> None:
    with patch.object(hr.context_compiler, "compile_messages", AsyncMock()) as compile_:
        out = await hr.preview(
            [], {"headroom": {"enabled": False}}, None, workspace="w", input_rate_per_1m=None
        )
    assert out.status == "skipped" and out.reason == "disabled"
    compile_.assert_not_called()


async def test_preview_without_compiler_service() -> None:
    with patch.object(hr.context_compiler, "enabled", return_value=False):
        out = await hr.preview(
            [], None, {"enabled": True, "mode": "token"}, workspace="w", input_rate_per_1m=None
        )
    assert out.status == "skipped" and out.reason == "compiler_unavailable"
    assert out.config["mode"] == "token" and out.config["kompress"] is True  # contract defaults


async def test_preview_reads_headroom_token_report_and_prices_saving() -> None:
    report = {
        "before": 2000,
        "after": 1100,
        "headroom": {
            "status": "applied",
            "mode": "token",
            "tokens_before": 1800,
            "tokens_after": 1100,
            "tokens_saved": 700,
        },
    }
    compile_ = AsyncMock(return_value=([{"role": "user", "content": "x"}], None, report))
    with (
        patch.object(hr.context_compiler, "enabled", return_value=True),
        patch.object(hr.context_compiler, "compile_messages", compile_),
    ):
        out = await hr.preview(
            [{"role": "user", "content": "x"}],
            {"stages": {"tools": True}, "headroom": {"enabled": False}},
            {"enabled": True, "mode": "token", "min_tokens": 100},
            workspace="w",
            input_rate_per_1m=Decimal("3"),
        )
    sent = compile_.await_args.args[1]
    assert sent["stages"] == {"tools": True}  # the route's other stages still run
    assert sent["headroom"]["enabled"] is True and sent["headroom"]["min_tokens"] == 100
    assert (out.status, out.mode, out.tokens_before, out.tokens_after, out.tokens_saved) == (
        "applied",
        "token",
        1800,
        1100,
        700,
    )
    assert out.cost_saved_usd == Decimal("0.00210000")


async def test_preview_falls_back_to_report_totals_and_fails_open() -> None:
    with (
        patch.object(hr.context_compiler, "enabled", return_value=True),
        patch.object(
            hr.context_compiler,
            "compile_messages",
            AsyncMock(return_value=([], None, {"before": 900, "after": 900})),
        ),
    ):
        out = await hr.preview(
            [], {"headroom": {"enabled": True}}, None, workspace="w", input_rate_per_1m=None
        )
    assert out.status == "skipped" and out.reason == "no_savings" and out.tokens_saved == 0
    with (
        patch.object(hr.context_compiler, "enabled", return_value=True),
        patch.object(
            hr.context_compiler, "compile_messages", AsyncMock(return_value=([], None, None))
        ),
    ):
        out = await hr.preview(
            [], {"headroom": {"enabled": True}}, None, workspace="w", input_rate_per_1m=None
        )
    assert out.status == "failed_open" and out.reason == "compiler_error"


def test_normalise_config_coerces_and_defaults() -> None:
    cfg = hr.normalise_config(
        {"enabled": 1, "mode": "turbo", "min_tokens": "-5", "protect_recent_turns": "x"}
    )
    assert cfg["enabled"] is True and cfg["mode"] == "cache"
    assert cfg["min_tokens"] == 0 and cfg["protect_recent_turns"] == 2
    assert cfg["verbosity_steering"] is False and cfg["lossless_only"] is False
