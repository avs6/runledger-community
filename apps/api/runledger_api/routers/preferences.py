"""User preferences API (review W2-C): saved views, pinned filters, recent items, settings.

Prefix: /preferences
Auth: a dashboard session (``require_user``). Rows are private to the calling user in
the current workspace; another user's row is a 404, never a 403, so ids do not leak.

Endpoints
---------
GET    /preferences                 List the caller's preferences (?kind=&scope=, paged)
POST   /preferences                 Create (saved views, pins and recents upsert by scope+name)
GET    /preferences/settings        UI settings with defaults (density, time_format)
PUT    /preferences/settings        Update UI settings (partial)
DELETE /preferences                 Bulk clear one kind (?kind=recent_item&scope=)
GET    /preferences/{id}            Get one
PATCH  /preferences/{id}            Rename / change value / reorder
DELETE /preferences/{id}            Delete one

These are UI conveniences: nothing here changes what the API enforces, so writes are
not audited.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import require_user
from runledger_api.core.pagination import PageDep, paginate
from runledger_api.core.ratelimit import management_rate_limit
from runledger_api.models.tenant import User, Workspace
from runledger_api.models.user_preferences import (
    PREFERENCE_KINDS,
    RECENT_LIMIT,
    RECENT_TYPES,
    SETTING_DEFAULTS,
    SETTINGS,
    VIEW_PAGES,
    UserPreference,
)
from runledger_api.schemas.preferences import (
    PreferenceCreate,
    PreferenceList,
    PreferenceResponse,
    PreferenceSettings,
    PreferenceSettingsUpdate,
    PreferenceUpdate,
)

router = APIRouter(
    prefix="/preferences",
    tags=["preferences"],
    dependencies=[Depends(management_rate_limit)],
)

DbDep = Annotated[AsyncSession, Depends(get_db)]
UserSessionDep = Annotated[tuple[Workspace, User], Depends(require_user)]

# Per (user, workspace, scope) caps, so the table stays small.
MAX_PER_SCOPE = {"saved_view": 100, "pinned_filter": 20}
MAX_QUERY = 4000
MAX_LABEL = 200
MAX_HREF = 500


def _unprocessable(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)


def _safe_href(href: Any) -> str:
    """Recent-item links must be same-app paths ("/runs/…"), never URLs or schemes."""
    if not isinstance(href, str) or not href.startswith("/") or href.startswith("//"):
        raise _unprocessable("value.href must be an app path starting with '/'")
    if len(href) > MAX_HREF or "\\" in href or any(ord(c) < 32 for c in href):
        raise _unprocessable("value.href is not a valid app path")
    return href


def validate_preference(kind: str, scope: str, name: str, value: dict[str, Any]) -> dict[str, Any]:
    """Check scope/name/value for a kind and return the normalised value."""
    if kind in ("saved_view", "pinned_filter"):
        if scope not in VIEW_PAGES:
            raise _unprocessable(f"scope must be one of: {', '.join(VIEW_PAGES)}")
        if len(name) > 120:
            raise _unprocessable("name must be at most 120 characters")
        query = value.get("query", "")
        if not isinstance(query, str) or len(query) > MAX_QUERY:
            raise _unprocessable(f"value.query must be a string of at most {MAX_QUERY} characters")
        return {"query": query.lstrip("?")}
    if kind == "recent_item":
        if scope not in RECENT_TYPES:
            raise _unprocessable(f"scope must be one of: {', '.join(RECENT_TYPES)}")
        label = value.get("label") or name
        if not isinstance(label, str) or len(label) > MAX_LABEL:
            raise _unprocessable(f"value.label must be a string of at most {MAX_LABEL} characters")
        return {"label": label, "href": _safe_href(value.get("href"))}
    if kind == "setting":
        if scope != "global":
            raise _unprocessable("settings use scope 'global'")
        allowed = SETTINGS.get(name)
        if allowed is None:
            raise _unprocessable(f"unknown setting; known: {', '.join(SETTINGS)}")
        if value.get("value") not in allowed:
            raise _unprocessable(f"value.value for {name} must be one of: {', '.join(allowed)}")
        return {"value": value["value"]}
    raise _unprocessable(f"kind must be one of: {', '.join(PREFERENCE_KINDS)}")


def _owned(workspace: Workspace, user: User) -> list[Any]:
    return [UserPreference.workspace_id == workspace.id, UserPreference.user_id == user.id]


async def _get_owned(
    db: AsyncSession, workspace: Workspace, user: User, pref_id: uuid.UUID
) -> UserPreference:
    pref = await db.get(UserPreference, pref_id)
    if pref is None or pref.workspace_id != workspace.id or pref.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Preference not found")
    return pref


async def _find(
    db: AsyncSession, workspace: Workspace, user: User, kind: str, scope: str, name: str
) -> UserPreference | None:
    return (
        await db.execute(
            select(UserPreference).where(
                *_owned(workspace, user),
                UserPreference.kind == kind,
                UserPreference.scope == scope,
                UserPreference.name == name,
            )
        )
    ).scalar_one_or_none()


async def _trim_recent(db: AsyncSession, workspace: Workspace, user: User) -> None:
    keep = (
        select(UserPreference.id)
        .where(*_owned(workspace, user), UserPreference.kind == "recent_item")
        .order_by(UserPreference.updated_at.desc(), UserPreference.id)
        .limit(RECENT_LIMIT)
    )
    await db.execute(
        delete(UserPreference)
        .where(
            *_owned(workspace, user),
            UserPreference.kind == "recent_item",
            UserPreference.id.not_in(keep.scalar_subquery()),
        )
        .execution_options(synchronize_session=False)
    )


def _order(kind: str | None) -> list[Any]:
    if kind == "recent_item":
        return [UserPreference.updated_at.desc(), UserPreference.id]
    return [
        UserPreference.kind,
        UserPreference.scope,
        UserPreference.position,
        UserPreference.name,
        UserPreference.id,
    ]


@router.get("", response_model=PreferenceList)
async def list_preferences(
    ws_user: UserSessionDep,
    db: DbDep,
    page: PageDep,
    response: Response,
    kind: Annotated[str | None, Query(pattern="^(" + "|".join(PREFERENCE_KINDS) + ")$")] = None,
    scope: Annotated[str | None, Query(max_length=64)] = None,
) -> PreferenceList:
    workspace, user = ws_user
    stmt = select(UserPreference).where(*_owned(workspace, user))
    if kind:
        stmt = stmt.where(UserPreference.kind == kind)
    if scope:
        stmt = stmt.where(UserPreference.scope == scope)
    rows = await paginate(db, stmt.order_by(*_order(kind)), page, response)
    return PreferenceList(
        items=[PreferenceResponse.model_validate(r) for r in rows],
        total=int(response.headers.get("X-Total-Count", len(rows))),
    )


@router.post("", response_model=PreferenceResponse, status_code=status.HTTP_201_CREATED)
async def create_preference(
    body: PreferenceCreate, ws_user: UserSessionDep, db: DbDep, response: Response
) -> PreferenceResponse:
    """Create a preference, or update the existing one with the same kind, scope and name.

    Upserting keeps "save the current filters as X" and "visit X again" one call. A new
    row answers 201; an updated one 200.
    """
    workspace, user = ws_user
    name = body.name.strip()
    if not name:
        raise _unprocessable("name cannot be blank")
    value = validate_preference(body.kind, body.scope, name, body.value)
    pref = await _find(db, workspace, user, body.kind, body.scope, name)
    now = datetime.now(UTC)
    if pref is None:
        cap = MAX_PER_SCOPE.get(body.kind)
        if cap is not None:
            count = (
                await db.execute(
                    select(func.count(UserPreference.id)).where(
                        *_owned(workspace, user),
                        UserPreference.kind == body.kind,
                        UserPreference.scope == body.scope,
                    )
                )
            ).scalar_one()
            if int(count or 0) >= cap:
                raise HTTPException(
                    status.HTTP_409_CONFLICT, f"At most {cap} {body.kind}s per page"
                )
        pref = UserPreference(
            workspace_id=workspace.id,
            user_id=user.id,
            kind=body.kind,
            scope=body.scope,
            name=name,
            value=value,
            position=body.position,
            created_at=now,
            updated_at=now,
        )
        db.add(pref)
    else:
        pref.value = value
        pref.position = body.position or pref.position
        pref.updated_at = now
        response.status_code = status.HTTP_200_OK
    try:
        await db.flush()
        if body.kind == "recent_item":
            await _trim_recent(db, workspace, user)
        await db.commit()
    except sa.exc.IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Preference already exists") from exc
    await db.refresh(pref)
    return PreferenceResponse.model_validate(pref)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_preferences(
    ws_user: UserSessionDep,
    db: DbDep,
    kind: Annotated[str, Query(pattern="^(" + "|".join(PREFERENCE_KINDS) + ")$")],
    scope: Annotated[str | None, Query(max_length=64)] = None,
) -> Response:
    """Delete all of the caller's preferences of one kind (e.g. "clear recent items")."""
    workspace, user = ws_user
    stmt = delete(UserPreference).where(*_owned(workspace, user), UserPreference.kind == kind)
    if scope:
        stmt = stmt.where(UserPreference.scope == scope)
    await db.execute(stmt.execution_options(synchronize_session=False))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _settings(db: AsyncSession, workspace: Workspace, user: User) -> PreferenceSettings:
    rows = (
        await db.execute(
            select(UserPreference.name, UserPreference.value).where(
                *_owned(workspace, user), UserPreference.kind == "setting"
            )
        )
    ).all()
    values: dict[str, Any] = dict(SETTING_DEFAULTS)
    for name, value in rows:
        if name in SETTINGS and isinstance(value, dict) and value.get("value") in SETTINGS[name]:
            values[name] = value["value"]
    return PreferenceSettings(**values)


@router.get("/settings", response_model=PreferenceSettings)
async def get_settings(ws_user: UserSessionDep, db: DbDep) -> PreferenceSettings:
    workspace, user = ws_user
    return await _settings(db, workspace, user)


@router.put("/settings", response_model=PreferenceSettings)
async def update_settings(
    body: PreferenceSettingsUpdate, ws_user: UserSessionDep, db: DbDep
) -> PreferenceSettings:
    workspace, user = ws_user
    now = datetime.now(UTC)
    for key, val in body.model_dump(exclude_none=True).items():
        pref = await _find(db, workspace, user, "setting", "global", key)
        if pref is None:
            db.add(
                UserPreference(
                    workspace_id=workspace.id,
                    user_id=user.id,
                    kind="setting",
                    scope="global",
                    name=key,
                    value={"value": val},
                    created_at=now,
                    updated_at=now,
                )
            )
        else:
            pref.value = {"value": val}
            pref.updated_at = now
    await db.commit()
    return await _settings(db, workspace, user)


@router.get("/{pref_id}", response_model=PreferenceResponse)
async def get_preference(
    pref_id: uuid.UUID, ws_user: UserSessionDep, db: DbDep
) -> PreferenceResponse:
    workspace, user = ws_user
    return PreferenceResponse.model_validate(await _get_owned(db, workspace, user, pref_id))


@router.patch("/{pref_id}", response_model=PreferenceResponse)
async def update_preference(
    pref_id: uuid.UUID, body: PreferenceUpdate, ws_user: UserSessionDep, db: DbDep
) -> PreferenceResponse:
    workspace, user = ws_user
    pref = await _get_owned(db, workspace, user, pref_id)
    name = body.name.strip() if body.name is not None else pref.name
    if not name:
        raise _unprocessable("name cannot be blank")
    if pref.kind == "setting" and name != pref.name:
        raise _unprocessable("a setting cannot be renamed")
    value = body.value if body.value is not None else pref.value
    pref.value = validate_preference(pref.kind, pref.scope, name, value)
    pref.name = name
    if body.position is not None:
        pref.position = body.position
    pref.updated_at = datetime.now(UTC)
    try:
        await db.commit()
    except sa.exc.IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A preference with that name exists") from exc
    await db.refresh(pref)
    return PreferenceResponse.model_validate(pref)


@router.delete("/{pref_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_preference(pref_id: uuid.UUID, ws_user: UserSessionDep, db: DbDep) -> Response:
    workspace, user = ws_user
    await db.delete(await _get_owned(db, workspace, user, pref_id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
