"""Power-user features (review W2-C): preferences API, global search, workflow bulk actions.

The unit tests run against the mocked DB. The ``pg`` tests at the bottom drive the real
app (real auth, real session keys) against a migrated Postgres and skip unless
``RUNLEDGER_TEST_DATABASE_URL`` is set (see tests/test_security_pg.py for the recipe).
They cover workspace isolation of search and of preferences end to end.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from runledger_api.routers.preferences import validate_preference
from runledger_api.routers.search import _like, _prefix

# ── Preference validation ─────────────────────────────────────────────────────


def test_saved_view_value_is_normalised() -> None:
    assert validate_preference("saved_view", "runs", "Failed", {"query": "?status=failed"}) == {
        "query": "status=failed"
    }


@pytest.mark.parametrize(
    ("kind", "scope", "name", "value"),
    [
        ("saved_view", "billing", "x", {"query": ""}),  # unknown page
        ("saved_view", "runs", "x" * 121, {"query": ""}),  # name too long
        ("pinned_filter", "runs", "x", {"query": 5}),  # query not a string
        ("recent_item", "run", "abc", {"label": "r", "href": "https://evil.test/x"}),
        ("recent_item", "run", "abc", {"label": "r", "href": "//evil.test/x"}),
        ("recent_item", "run", "abc", {"label": "r", "href": "javascript:alert(1)"}),
        ("recent_item", "budget", "abc", {"label": "r", "href": "/budgets"}),
        ("setting", "global", "theme", {"value": "dark"}),  # unknown setting
        ("setting", "global", "density", {"value": "tiny"}),
        ("setting", "runs", "density", {"value": "compact"}),
    ],
)
def test_invalid_preferences_are_rejected(
    kind: str, scope: str, name: str, value: dict[str, Any]
) -> None:
    with pytest.raises(HTTPException) as exc:
        validate_preference(kind, scope, name, value)
    assert exc.value.status_code == 422


def test_recent_item_keeps_only_label_and_href() -> None:
    out = validate_preference(
        "recent_item", "workflow", "wf-1", {"label": "Triage", "href": "/workflows/1", "x": 1}
    )
    assert out == {"label": "Triage", "href": "/workflows/1"}


def test_search_patterns_escape_like_wildcards() -> None:
    assert _like("50%_off") == "%50\\%\\_off%"
    assert _prefix("a\\b") == "a\\\\b%"


# ── Preferences API (mocked DB) ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_create_preference_rejects_unknown_kind(authed_client: AsyncClient) -> None:
    resp = await authed_client.post(
        "/preferences", json={"kind": "bookmark", "scope": "runs", "name": "x"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_other_users_preference_is_404(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    mock_db_session.get = AsyncMock(
        return_value=SimpleNamespace(workspace_id=uuid.uuid4(), user_id=uuid.uuid4())
    )
    pid = uuid.uuid4()
    assert (await authed_client.get(f"/preferences/{pid}")).status_code == 404
    assert (await authed_client.patch(f"/preferences/{pid}", json={"name": "y"})).status_code == 404
    assert (await authed_client.delete(f"/preferences/{pid}")).status_code == 404


@pytest.mark.asyncio
async def test_settings_default_when_unset(authed_client: AsyncClient) -> None:
    resp = await authed_client.get("/preferences/settings")
    assert resp.status_code == 200
    assert resp.json() == {"density": "comfortable", "time_format": "relative"}


@pytest.mark.asyncio
async def test_settings_reject_unknown_values(authed_client: AsyncClient) -> None:
    resp = await authed_client.put("/preferences/settings", json={"density": "tiny"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_preferences_need_a_user_session(client: AsyncClient) -> None:
    resp = await client.get("/preferences")
    assert resp.status_code in (401, 403)


@pytest.mark.asyncio
async def test_old_saved_view_routes_are_gone(authed_client: AsyncClient) -> None:
    resp = await authed_client.get("/runs/saved-views")
    # /runs/{run_id} catches the path and rejects the non-UUID id.
    assert resp.status_code in (404, 422)


# ── Search (mocked DB) ────────────────────────────────────────────────────────


@pytest.fixture
async def search_client(authed_client: AsyncClient) -> AsyncGenerator[AsyncClient]:
    """authed_client plus a session user (a platform admin, so API keys are visible)."""
    from runledger_api.core.deps import get_current_user
    from runledger_api.main import app

    admin = SimpleNamespace(id=uuid.uuid4(), is_platform_admin=True, is_active=True)
    app.dependency_overrides[get_current_user] = lambda: admin
    yield authed_client


@pytest.mark.asyncio
async def test_search_rejects_unknown_types(search_client: AsyncClient) -> None:
    resp = await search_client.get("/search", params={"q": "x", "types": "run,budget"})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_search_requires_query(search_client: AsyncClient) -> None:
    assert (await search_client.get("/search")).status_code == 422
    assert (await search_client.get("/search", params={"q": "   "})).status_code == 422


@pytest.mark.asyncio
async def test_search_merges_and_pages(
    search_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    now = datetime.now(UTC)
    wf = SimpleNamespace(
        id=uuid.uuid4(), name="Support", feature_tag="support", status="active", updated_at=now
    )
    route = SimpleNamespace(
        id=uuid.uuid4(), alias="support-fast", provider="openai", target_model="m", is_active=True
    )

    def result(count: int, rows: list[Any]) -> MagicMock:
        r = MagicMock()
        r.scalar_one.return_value = count
        r.scalars.return_value = iter(rows)
        return r

    # Each type: a count query, then (only when count > 0) a rows query.
    mock_db_session.execute = AsyncMock(
        side_effect=[
            result(0, []),  # run count
            result(1, [wf]),  # workflow count
            result(1, [wf]),  # workflow rows
            result(0, []),  # api_key count (caller is admin)
            result(1, [route]),  # route count
            result(1, [route]),  # route rows
        ]
    )
    resp = await search_client.get("/search", params={"q": "support", "limit": 1, "offset": 1})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 2
    assert body["counts"] == {"run": 0, "workflow": 1, "api_key": 0, "route": 1}
    assert [h["type"] for h in body["items"]] == ["route"]
    assert body["items"][0]["href"].startswith("/gateway?tab=routes")
    assert resp.headers["x-total-count"] == "2"


# ── Workflow bulk actions (mocked DB) ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_bulk_reports_missing_workflows(
    authed_client: AsyncClient, mock_db_session: AsyncMock
) -> None:
    from runledger_api.core.deps import require_workspace_writer
    from runledger_api.main import app

    app.dependency_overrides[require_workspace_writer] = lambda: None
    empty = MagicMock()
    empty.scalars.return_value = iter([])
    mock_db_session.execute = AsyncMock(return_value=empty)
    missing = str(uuid.uuid4())
    resp = await authed_client.post("/workflows/bulk", json={"ids": [missing], "action": "archive"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "action": "archive",
        "updated": [],
        "failed": [{"id": missing, "detail": "Workflow not found"}],
    }


@pytest.mark.asyncio
async def test_bulk_validates_action(authed_client: AsyncClient) -> None:
    resp = await authed_client.post(
        "/workflows/bulk", json={"ids": [str(uuid.uuid4())], "action": "delete"}
    )
    assert resp.status_code == 422


# ── Postgres: real auth, real rows ────────────────────────────────────────────

PG_URL = os.getenv("RUNLEDGER_TEST_DATABASE_URL", "")
needs_pg = pytest.mark.skipif(
    not PG_URL, reason="needs a migrated Postgres (set RUNLEDGER_TEST_DATABASE_URL)"
)
MARK = "pwrsearch"


@pytest.fixture
async def pg_world() -> AsyncGenerator[dict[str, Any]]:
    """Org A: workspace wa (admin ua, viewer va) and wa2. Org B: wb (admin ub).

    Every workspace gets a run, a workflow, an API key and a route whose names contain
    MARK, so a search that leaks across workspaces would return the other's rows.
    """
    from runledger_api.models.agents import WorkflowDefinition
    from runledger_api.models.events import AgentRun, RunStatusEnum
    from runledger_api.models.gateway import GatewayRoute
    from runledger_api.models.tenant import (
        ApiKey,
        Tenant,
        User,
        Workspace,
        WorkspaceRoleEnum,
        WorkspaceUser,
    )
    from runledger_api.services.auth import _hmac_hash
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(PG_URL)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    sfx = uuid.uuid4().hex[:8]
    w: dict[str, Any] = {"maker": maker}
    async with maker() as db:
        ta = Tenant(id=uuid.uuid4(), slug=f"pa-{sfx}", name="Org A")
        tb = Tenant(id=uuid.uuid4(), slug=f"pb-{sfx}", name="Org B")
        db.add_all([ta, tb])
        await db.flush()
        spaces = {
            "wa": Workspace(id=uuid.uuid4(), tenant_id=ta.id, name=f"wa-{sfx}"),
            "wa2": Workspace(id=uuid.uuid4(), tenant_id=ta.id, name=f"wa2-{sfx}"),
            "wb": Workspace(id=uuid.uuid4(), tenant_id=tb.id, name=f"wb-{sfx}"),
        }
        db.add_all(spaces.values())
        await db.flush()
        for name, ws in spaces.items():
            w[name] = ws.id
            run_id = uuid.uuid4()
            db.add(
                AgentRun(
                    id=run_id,
                    workspace_id=ws.id,
                    feature_tag=f"{MARK}-{name}",
                    status=RunStatusEnum.succeeded,
                    started_at=datetime.now(UTC) - timedelta(minutes=5),
                )
            )
            db.add(
                WorkflowDefinition(
                    id=uuid.uuid4(),
                    workspace_id=ws.id,
                    name=f"{MARK} flow {name}",
                    status="active",
                )
            )
            db.add(
                ApiKey(
                    id=uuid.uuid4(),
                    workspace_id=ws.id,
                    key_hash=_hmac_hash(f"wl-{name}-{sfx}"),
                    key_prefix=f"rl_wl_{name}"[:24],
                    name=f"{MARK} key {name}",
                    is_session=False,
                )
            )
            db.add(
                GatewayRoute(
                    id=uuid.uuid4(),
                    workspace_id=ws.id,
                    alias=f"{MARK}-route-{name}",
                    provider="openai",
                    target_model="gpt-4o-mini",
                )
            )
            w[f"run_{name}"] = str(run_id)
        for uname, ws_name, role in (
            ("ua", "wa", WorkspaceRoleEnum.workspace_admin),
            ("va", "wa", WorkspaceRoleEnum.viewer),
            ("ub", "wb", WorkspaceRoleEnum.workspace_admin),
        ):
            user = User(id=uuid.uuid4(), email=f"{uname}-{sfx}@example.test", password_hash="x")
            db.add(user)
            await db.flush()
            db.add(WorkspaceUser(workspace_id=spaces[ws_name].id, user_id=user.id, role=role))
            raw = f"rl_test_{uname}_{uuid.uuid4().hex}"
            db.add(
                ApiKey(
                    id=uuid.uuid4(),
                    workspace_id=spaces[ws_name].id,
                    key_hash=_hmac_hash(raw),
                    key_prefix=raw[:24],
                    is_session=True,
                    user_id=user.id,
                    created_by=user.email,
                )
            )
            w[f"key_{uname}"] = raw
        await db.commit()
    yield w
    await engine.dispose()


@pytest.fixture
async def pg_http(pg_world: dict[str, Any]) -> AsyncGenerator[AsyncClient]:
    from runledger_api.core.db import get_db
    from runledger_api.core.redis import get_redis
    from runledger_api.main import app

    maker = pg_world["maker"]

    async def override_db() -> AsyncGenerator[Any]:
        async with maker() as session:
            yield session

    redis = AsyncMock()
    redis.incr = AsyncMock(return_value=1)
    redis.get = AsyncMock(return_value=None)
    redis.ttl = AsyncMock(return_value=60)

    async def override_redis() -> AsyncMock:
        return redis

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_redis] = override_redis
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            yield c
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_redis, None)


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@needs_pg
@pytest.mark.asyncio
async def test_pg_search_is_workspace_scoped(
    pg_world: dict[str, Any], pg_http: AsyncClient
) -> None:
    resp = await pg_http.get("/search", params={"q": MARK}, headers=_auth(pg_world["key_ua"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["counts"] == {"run": 1, "workflow": 1, "api_key": 1, "route": 1}
    text = resp.text
    assert '-wa"' in text or "flow wa" in text
    for other in ("wa2", "wb"):
        assert f"flow {other}" not in text and f"route-{other}" not in text
        assert f"key {other}" not in text and pg_world[f"run_{other}"] not in text
    # Session keys never appear as API-key hits; hashes never leak.
    assert "key_hash" not in text
    hrefs = {h["type"]: h["href"] for h in body["items"]}
    assert hrefs["run"] == f"/runs/{pg_world['run_wa']}"

    # Org B's admin sees only org B.
    other = await pg_http.get("/search", params={"q": MARK}, headers=_auth(pg_world["key_ub"]))
    assert other.status_code == 200
    assert "flow wb" in other.text and "flow wa" not in other.text


@needs_pg
@pytest.mark.asyncio
async def test_pg_search_hides_api_keys_from_non_admins(
    pg_world: dict[str, Any], pg_http: AsyncClient
) -> None:
    resp = await pg_http.get("/search", params={"q": MARK}, headers=_auth(pg_world["key_va"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "api_key" not in body["counts"]
    assert body["skipped_types"] == ["api_key"]
    assert all(h["type"] != "api_key" for h in body["items"])


@needs_pg
@pytest.mark.asyncio
async def test_pg_search_pages(pg_world: dict[str, Any], pg_http: AsyncClient) -> None:
    seen: list[str] = []
    for offset in range(4):
        resp = await pg_http.get(
            "/search",
            params={"q": MARK, "limit": 1, "offset": offset},
            headers=_auth(pg_world["key_ua"]),
        )
        assert resp.status_code == 200
        items = resp.json()["items"]
        assert len(items) == 1
        seen.append(items[0]["type"])
    assert seen == ["run", "workflow", "api_key", "route"]
    last = await pg_http.get(
        "/search", params={"q": MARK, "limit": 1, "offset": 4}, headers=_auth(pg_world["key_ua"])
    )
    assert last.json()["items"] == [] and last.headers["x-has-more"] == "false"


@needs_pg
@pytest.mark.asyncio
async def test_pg_preferences_crud_and_isolation(
    pg_world: dict[str, Any], pg_http: AsyncClient
) -> None:
    ua, va = _auth(pg_world["key_ua"]), _auth(pg_world["key_va"])
    view = {
        "kind": "saved_view",
        "scope": "runs",
        "name": "Failed",
        "value": {"query": "status=failed"},
    }
    created = await pg_http.post("/preferences", json=view, headers=ua)
    assert created.status_code == 201, created.text
    pid = created.json()["id"]
    # Same name again: upsert (200), same row.
    again = await pg_http.post(
        "/preferences", json={**view, "value": {"query": "status=failed&model=x"}}, headers=ua
    )
    assert again.status_code == 200 and again.json()["id"] == pid
    assert again.json()["value"]["query"] == "status=failed&model=x"

    listed = await pg_http.get("/preferences", params={"kind": "saved_view"}, headers=ua)
    assert [p["id"] for p in listed.json()["items"]] == [pid]

    # Another user in the same workspace sees nothing and cannot touch the row.
    assert (await pg_http.get("/preferences", headers=va)).json()["items"] == []
    assert (await pg_http.get(f"/preferences/{pid}", headers=va)).status_code == 404
    assert (await pg_http.delete(f"/preferences/{pid}", headers=va)).status_code == 404

    renamed = await pg_http.patch(f"/preferences/{pid}", json={"name": "Failures"}, headers=ua)
    assert renamed.status_code == 200 and renamed.json()["name"] == "Failures"

    settings = await pg_http.put(
        "/preferences/settings", json={"density": "compact", "time_format": "absolute"}, headers=ua
    )
    assert settings.json() == {"density": "compact", "time_format": "absolute"}
    assert (await pg_http.get("/preferences/settings", headers=va)).json()[
        "density"
    ] == "comfortable"

    for i in range(25):
        r = await pg_http.post(
            "/preferences",
            json={
                "kind": "recent_item",
                "scope": "run",
                "name": f"run-{i}",
                "value": {"label": f"Run {i}", "href": f"/runs/{i}"},
            },
            headers=ua,
        )
        assert r.status_code == 201, r.text
    recents = await pg_http.get("/preferences", params={"kind": "recent_item"}, headers=ua)
    names = [p["name"] for p in recents.json()["items"]]
    assert len(names) == 20 and names[0] == "run-24"

    cleared = await pg_http.delete("/preferences", params={"kind": "recent_item"}, headers=ua)
    assert cleared.status_code == 204
    assert (await pg_http.get("/preferences", params={"kind": "recent_item"}, headers=ua)).json()[
        "total"
    ] == 0

    assert (await pg_http.delete(f"/preferences/{pid}", headers=ua)).status_code == 204
    assert (await pg_http.get(f"/preferences/{pid}", headers=ua)).status_code == 404


@needs_pg
@pytest.mark.asyncio
async def test_pg_workflow_bulk_archive_and_restore(
    pg_world: dict[str, Any], pg_http: AsyncClient
) -> None:
    ua, ub = _auth(pg_world["key_ua"]), _auth(pg_world["key_ub"])
    ids = []
    for tag in ("bulk-a", "bulk-b"):
        r = await pg_http.post("/workflows", json={"name": tag, "feature_tag": tag}, headers=ua)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    foreign = (await pg_http.get("/workflows", params={"q": MARK}, headers=ub)).json()
    foreign_id = foreign["workflows"][0]["id"]

    archived = await pg_http.post(
        "/workflows/bulk", json={"ids": [*ids, foreign_id], "action": "archive"}, headers=ua
    )
    assert archived.status_code == 200, archived.text
    body = archived.json()
    assert body["updated"] == ids
    # Another org's workflow is "not found", never archived.
    assert body["failed"] == [{"id": foreign_id, "detail": "Workflow not found"}]
    still = await pg_http.get(f"/workflows/{foreign_id}", headers=ub)
    assert still.json()["status"] == "active"

    # A new live workflow takes bulk-a's tag, so restoring bulk-a must fail on its own.
    clash = await pg_http.post(
        "/workflows", json={"name": "taker", "feature_tag": "bulk-a"}, headers=ua
    )
    assert clash.status_code == 201
    restored = await pg_http.post(
        "/workflows/bulk", json={"ids": ids, "action": "restore"}, headers=ua
    )
    body = restored.json()
    assert body["updated"] == [ids[1]]
    assert body["failed"][0]["id"] == ids[0] and "bulk-a" in body["failed"][0]["detail"]
    states = {i: (await pg_http.get(f"/workflows/{i}", headers=ua)).json()["status"] for i in ids}
    assert states == {ids[0]: "archived", ids[1]: "active"}
