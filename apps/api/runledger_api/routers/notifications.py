"""In-app notification centre (W2-D).

Prefix: /notifications
Auth: dashboard session (read state is per user)

GET    /notifications                 Alert firings, guardrail alerts, budget breaches and
                                      pending approvals, newest first
GET    /notifications/unread-count    Badge count for the bell
POST   /notifications/read            Mark ids (or all) read
DELETE /notifications/{id}/read       Mark one unread again

Items are not stored: they are built from ``alert_firings``, pending ``approvals``,
``guardrail_alerts`` and ``budget_breaches`` and filtered by role (alerts: org admins;
approvals: workspace admins and above; guardrail alerts and budget breaches: every
workspace member, the same audience as their own list endpoints). Creating or deleting
notifications is not offered on purpose: they come and go with the records they
describe (an approval leaves the feed once decided).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import require_user
from runledger_api.core.ratelimit import analytics_rate_limit
from runledger_api.schemas.notifications import (
    MarkReadRequest,
    MarkReadResult,
    NotificationList,
    UnreadCount,
)
from runledger_api.services import notification_centre as svc

router = APIRouter(
    prefix="/notifications",
    tags=["notifications"],
    dependencies=[Depends(analytics_rate_limit)],
)

DbDep = Annotated[AsyncSession, Depends(get_db)]
UserDep = Annotated[tuple[Any, Any], Depends(require_user)]


@router.get("", response_model=NotificationList)
async def list_notifications(
    auth: UserDep,
    db: DbDep,
    unread_only: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
) -> NotificationList:
    workspace, user = auth
    audience = await svc.audience_for(db, user, workspace)
    data = await svc.list_notifications(
        db, workspace.id, user.id, audience, unread_only=unread_only, limit=limit
    )
    return NotificationList.model_validate(data)


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(auth: UserDep, db: DbDep) -> UnreadCount:
    workspace, user = auth
    audience = await svc.audience_for(db, user, workspace)
    data = await svc.list_notifications(db, workspace.id, user.id, audience, limit=1)
    return UnreadCount(unread=data["unread"], sources=data["sources"])


@router.post("/read", response_model=MarkReadResult)
async def mark_read(body: MarkReadRequest, auth: UserDep, db: DbDep) -> MarkReadResult:
    workspace, user = auth
    audience = await svc.audience_for(db, user, workspace)
    visible = {
        i["id"]: (i["kind"], i["source_id"])
        for i in await svc.feed_items(db, workspace.id, audience)
    }
    if body.all:
        keys = list(visible.values())
        ignored: list[str] = []
    else:
        if not body.ids:
            raise HTTPException(422, "Pass ids or all=true")
        for raw in body.ids:
            try:
                svc.parse_id(raw)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        keys = [visible[i] for i in body.ids if i in visible]
        ignored = [i for i in body.ids if i not in visible]
    marked = await svc.mark_read(db, workspace.id, user.id, keys)
    data = await svc.list_notifications(db, workspace.id, user.id, audience, limit=1)
    return MarkReadResult(marked=marked, ignored=ignored, unread=data["unread"])


@router.delete("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_unread(notification_id: str, auth: UserDep, db: DbDep) -> Response:
    workspace, user = auth
    try:
        key = svc.parse_id(notification_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await svc.mark_unread(db, workspace.id, user.id, key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
