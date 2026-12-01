"""
GET /analytics/api-key-footprint/{id} — the API Keys page's "Observe" modal.

Regression: the recent-runs query selected AgentRun.started_at but the response read
row.created_at, so any key with runs got a 500. Rows here carry only the selected
columns, like SQLAlchemy Row objects, so reading an unselected column fails the test.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient


def _scalar(value: object) -> MagicMock:
    m = MagicMock()
    m.scalar_one_or_none = MagicMock(return_value=value)
    return m


def _one(row: object) -> MagicMock:
    m = MagicMock()
    m.one = MagicMock(return_value=row)
    return m


def _all(rows: list[object]) -> MagicMock:
    m = MagicMock()
    m.all = MagicMock(return_value=rows)
    return m


@pytest.mark.asyncio
async def test_footprint_with_runs_returns_200(
    authed_client: AsyncClient, mock_db_session: AsyncMock, mock_workspace: SimpleNamespace
) -> None:
    key_id = uuid.uuid4()
    run_id = uuid.uuid4()
    started = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    key = SimpleNamespace(
        id=key_id, workspace_id=mock_workspace.id, name="refund-agent", key_prefix="rl_test_abc"
    )
    mock_db_session.execute = AsyncMock(
        side_effect=[
            _scalar(key),
            _one(SimpleNamespace(run_count=1, total_cost=Decimal("0.0042"), total_tokens=480)),
            _all([SimpleNamespace(model="gpt-4o-mini")]),
            _all(
                [
                    SimpleNamespace(
                        id=run_id,
                        status="failed",
                        total_cost_usd=Decimal("0.0042"),
                        started_at=started,
                        feature_tag="refund-agent",
                    )
                ]
            ),
        ]
    )

    resp = await authed_client.get(f"/analytics/api-key-footprint/{key_id}")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["key_prefix"] == "rl_test_abc"
    assert body["run_count"] == 1
    assert body["models_used"] == ["gpt-4o-mini"]
    run = body["recent_runs"][0]
    assert run["id"] == str(run_id)
    assert run["started_at"] == started.isoformat()
    assert run["feature_tag"] == "refund-agent"
    assert run["status"] == "failed"


@pytest.mark.asyncio
async def test_footprint_unknown_key_is_404(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    mock_db_session.execute = AsyncMock(return_value=_scalar(None))
    resp = await authed_client.get(f"/analytics/api-key-footprint/{uuid.uuid4()}")
    assert resp.status_code == 404
