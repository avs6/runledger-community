"""Global search for the command palette (review W2-C).

``GET /search?q=<text>&types=run,workflow,api_key,route&limit=&offset=``

Searches the caller's current workspace only, across:

- ``run``: run id prefix, feature tag, session id, end user id (newest first). An
  ``access_group_id`` narrows runs to that group's dashboard filters, as the run list does.
- ``workflow``: name, feature tag, gateway alias, or exact id.
- ``api_key``: name or key prefix of live workload keys. Only workspace admins (and org
  or platform admins) see keys, the same rule as ``GET /api-keys``; for anyone else the
  type is reported in ``skipped_types``. Hashes are never returned.
- ``route``: gateway route alias, target model or provider.

Results are merged in type order and paged with ``limit``/``offset``; ``total`` and
``counts`` give the full match counts (also in ``X-Total-Count``).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import (
    _ORG_ADMIN_ROLES,
    _get_tenant_user,
    _get_workspace_user,
    get_current_user,
    get_current_workspace,
)
from runledger_api.core.ratelimit import analytics_rate_limit
from runledger_api.models.agents import WorkflowDefinition
from runledger_api.models.events import AgentRun
from runledger_api.models.gateway import GatewayRoute
from runledger_api.models.tenant import ApiKey, User, Workspace, WorkspaceRoleEnum
from runledger_api.schemas.preferences import SearchHit, SearchResponse
from runledger_api.services.observe import resolve_access_group, run_access_clauses

router = APIRouter(tags=["search"], dependencies=[Depends(analytics_rate_limit)])

DbDep = Annotated[AsyncSession, Depends(get_db)]
WorkspaceDep = Annotated[Workspace, Depends(get_current_workspace)]
UserDep = Annotated[User | None, Depends(get_current_user)]

SEARCH_TYPES = ("run", "workflow", "api_key", "route")
MAX_LIMIT = 50


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _prefix(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped}%"


def _ilike(col: Any, pattern: str) -> Any:
    return col.ilike(pattern, escape="\\")


def _as_uuid(q: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(q)
    except ValueError:
        return None


async def can_see_api_keys(db: AsyncSession, user: User | None, workspace: Workspace) -> bool:
    """Same rule as GET /api-keys: workspace admin, org admin or platform admin sessions."""
    if user is None:
        return False
    if user.is_platform_admin:
        return True
    tenant_user = await _get_tenant_user(user.id, workspace.tenant_id, db)
    if tenant_user is not None and tenant_user.role in _ORG_ADMIN_ROLES:
        return True
    ws_user = await _get_workspace_user(user.id, workspace.id, db)
    return ws_user is not None and ws_user.role == WorkspaceRoleEnum.workspace_admin


@dataclass
class _Source:
    type: str
    model: Any
    conds: list[Any]
    order: list[Any]
    hit: Any  # callable(row) -> SearchHit


def _sources(workspace: Workspace, q: str, access: list[Any]) -> dict[str, _Source]:
    like, prefix, exact = _like(q), _prefix(q), _as_uuid(q)
    ws = workspace.id

    run_match = [
        _ilike(cast(AgentRun.id, String), prefix),
        _ilike(AgentRun.feature_tag, like),
        _ilike(AgentRun.session_id, like),
        _ilike(AgentRun.end_user_id, like),
    ]
    wf_match = [
        _ilike(WorkflowDefinition.name, like),
        _ilike(WorkflowDefinition.feature_tag, like),
        _ilike(WorkflowDefinition.gateway_alias, like),
    ]
    if exact is not None:
        wf_match.append(WorkflowDefinition.id == exact)
    key_match = [_ilike(ApiKey.name, like), _ilike(ApiKey.key_prefix, prefix)]
    if exact is not None:
        key_match.append(ApiKey.id == exact)
    route_match = [
        _ilike(GatewayRoute.alias, like),
        _ilike(GatewayRoute.target_model, like),
        _ilike(GatewayRoute.provider, like),
    ]
    if exact is not None:
        route_match.append(GatewayRoute.id == exact)

    return {
        "run": _Source(
            "run",
            AgentRun,
            [AgentRun.workspace_id == ws, or_(*run_match), *access],
            [AgentRun.started_at.desc(), AgentRun.id],
            lambda r: SearchHit(
                type="run",
                id=str(r.id),
                title=f"Run {str(r.id)[:8]}",
                subtitle=" · ".join(
                    p for p in (r.feature_tag, getattr(r.status, "value", r.status)) if p
                )
                or None,
                href=f"/runs/{r.id}",
                updated_at=r.started_at,
            ),
        ),
        "workflow": _Source(
            "workflow",
            WorkflowDefinition,
            [WorkflowDefinition.workspace_id == ws, or_(*wf_match)],
            [WorkflowDefinition.updated_at.desc(), WorkflowDefinition.id],
            lambda r: SearchHit(
                type="workflow",
                id=str(r.id),
                title=r.name,
                subtitle=" · ".join(p for p in (r.feature_tag, r.status) if p) or None,
                href=f"/workflows/{r.id}",
                updated_at=r.updated_at,
            ),
        ),
        "api_key": _Source(
            "api_key",
            ApiKey,
            [
                ApiKey.workspace_id == ws,
                ApiKey.is_session.is_(False),
                ApiKey.revoked_at.is_(None),
                or_(*key_match),
            ],
            [ApiKey.created_at.desc(), ApiKey.id],
            lambda r: SearchHit(
                type="api_key",
                id=str(r.id),
                title=r.name or r.key_prefix,
                subtitle=f"{r.key_prefix}…",
                href=f"/api-keys/{r.id}",
                updated_at=r.last_used_at or r.created_at,
            ),
        ),
        "route": _Source(
            "route",
            GatewayRoute,
            [GatewayRoute.workspace_id == ws, or_(*route_match)],
            [GatewayRoute.priority, GatewayRoute.alias, GatewayRoute.id],
            lambda r: SearchHit(
                type="route",
                id=str(r.id),
                title=r.alias,
                subtitle=f"{r.provider} · {r.target_model}"
                + ("" if r.is_active else " · inactive"),
                href=f"/gateway?tab=routes&route={r.id}",
                updated_at=None,
            ),
        ),
    }


@router.get("/search", response_model=SearchResponse)
async def search(
    response: Response,
    workspace: WorkspaceDep,
    user: UserDep,
    db: DbDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
    types: Annotated[
        str | None, Query(max_length=100, description="Comma list of run,workflow,api_key,route")
    ] = None,
    access_group_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
) -> SearchResponse:
    text = q.strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "q cannot be blank")
    wanted = [t.strip() for t in types.split(",") if t.strip()] if types else list(SEARCH_TYPES)
    unknown = [t for t in wanted if t not in SEARCH_TYPES]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"unknown types {unknown}; allowed: {', '.join(SEARCH_TYPES)}",
        )
    skipped: list[str] = []
    if "api_key" in wanted and not await can_see_api_keys(db, user, workspace):
        wanted.remove("api_key")
        skipped.append("api_key")

    access = run_access_clauses(
        await resolve_access_group(db, workspace.id, access_group_id), [workspace.id]
    )
    sources = _sources(workspace, text, access)

    counts: dict[str, int] = {}
    hits: list[SearchHit] = []
    # Each type contributes at most offset+limit rows; merging in type order and slicing
    # gives a stable page without loading every match.
    window = offset + limit
    for t in SEARCH_TYPES:
        if t not in wanted:
            continue
        src = sources[t]
        counts[t] = int(
            (
                await db.execute(select(func.count()).select_from(src.model).where(*src.conds))
            ).scalar_one()
            or 0
        )
        if counts[t] == 0:
            continue
        rows = (
            await db.execute(select(src.model).where(*src.conds).order_by(*src.order).limit(window))
        ).scalars()
        hits.extend(src.hit(r) for r in rows)

    total = sum(counts.values())
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Has-More"] = "true" if offset + limit < total else "false"
    return SearchResponse(
        query=text,
        items=hits[offset:window],
        total=total,
        counts=counts,
        skipped_types=skipped,
    )
