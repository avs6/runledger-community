"""
Alert Rules API.

Prefix: /alerts
Auth: Bearer API key (workspace-scoped)

Endpoints
---------
POST   /alerts/rules          Create alert rule
GET    /alerts/rules          List alert rules (q, status, sort/dir, limit/offset)
POST   /alerts/rules/bulk     Enable, disable or delete up to 100 rules (per-item result)
PUT    /alerts/rules/{id}     Update / toggle rule
DELETE /alerts/rules/{id}     Delete rule
GET    /alerts/history        Recent alert firings

Access: workspace admins of the rule's workspace, org admins and platform admins (the
same audience the Alert Rules page is shown to).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import require_workspace_admin
from runledger_api.core.pagination import PageDep, paginate
from runledger_api.core.ratelimit import management_rate_limit
from runledger_api.models.alerts import AlertFiring, AlertRule
from runledger_api.models.tenant import Workspace
from runledger_api.schemas.alerts import (
    AlertFiringResponse,
    AlertHistoryList,
    AlertRuleCreate,
    AlertRuleList,
    AlertRuleResponse,
    AlertRuleUpdate,
)
from runledger_api.schemas.bulk import AlertRuleBulkAction, BulkFailure, BulkResult
from runledger_api.services.audit import emit_audit_event

router = APIRouter(
    prefix="/alerts",
    tags=["alerts"],
    dependencies=[Depends(management_rate_limit)],
)

DbDep = Annotated[AsyncSession, Depends(get_db)]
# Named OrgAdminDep for history; it admits workspace admins too (Wave 3.5 #30: the page is
# in the nav for workspace admins, so the API must not 403 them).
OrgAdminDep = Annotated[tuple[Any, ...], Depends(require_workspace_admin)]

ALERT_RULE_SORTS: dict[str, Any] = {
    "created_at": AlertRule.created_at,
    "name": AlertRule.name,
    "metric": AlertRule.metric,
    "threshold": AlertRule.threshold,
    "window_minutes": AlertRule.window_minutes,
    "is_active": AlertRule.is_active,
}


# ── Create rule ────────────────────────────────────────────────────────────────


@router.post("/rules", response_model=AlertRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_alert_rule(
    body: AlertRuleCreate,
    auth: OrgAdminDep,
    db: DbDep,
) -> AlertRuleResponse:
    workspace: Workspace = auth[0]
    rule = AlertRule(
        workspace_id=workspace.id,
        name=body.name,
        metric=body.metric,
        operator=body.operator,
        threshold=body.threshold,
        window_minutes=body.window_minutes,
        channel_id=body.channel_id,
        email_enabled=body.email_enabled,
    )
    db.add(rule)
    await db.flush()
    await db.commit()
    await db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


# ── List rules ─────────────────────────────────────────────────────────────────


@router.get("/rules", response_model=AlertRuleList)
async def list_alert_rules(
    auth: OrgAdminDep,
    db: DbDep,
    page: PageDep,
    response: Response,
    include_inactive: bool = Query(False),
    rule_status: Annotated[
        str | None,
        Query(
            alias="status",
            pattern="^(active|inactive|all)$",
            description="Overrides include_inactive",
        ),
    ] = None,
    q: Annotated[
        str | None, Query(max_length=200, description="Part of the name or metric")
    ] = None,
    sort: Annotated[
        str | None, Query(description="Sort key: " + ", ".join(ALERT_RULE_SORTS))
    ] = None,
    direction: Annotated[str, Query(alias="dir", pattern="^(asc|desc)$")] = "desc",
) -> AlertRuleList:
    workspace: Workspace = auth[0]
    if sort is not None and sort not in ALERT_RULE_SORTS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unknown sort {sort!r}; allowed: {', '.join(ALERT_RULE_SORTS)}",
        )
    stmt = select(AlertRule).where(AlertRule.workspace_id == workspace.id)
    wanted = rule_status or ("all" if include_inactive else "active")
    if wanted == "active":
        stmt = stmt.where(AlertRule.is_active.is_(True))
    elif wanted == "inactive":
        stmt = stmt.where(AlertRule.is_active.is_(False))
    if q and q.strip():
        text = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(
            or_(
                AlertRule.name.ilike(f"%{text}%", escape="\\"),
                AlertRule.metric.ilike(f"%{text}%", escape="\\"),
            )
        )
    if sort is None:
        stmt = stmt.order_by(AlertRule.created_at.desc(), AlertRule.id)
    else:
        col = ALERT_RULE_SORTS[sort]
        stmt = stmt.order_by(
            col.asc().nulls_last() if direction == "asc" else col.desc().nulls_last(),
            AlertRule.id,
        )
    rules = await paginate(db, stmt, page, response)
    return AlertRuleList(items=[AlertRuleResponse.model_validate(r) for r in rules])


# ── Bulk enable / disable / delete ─────────────────────────────────────────────


@router.post("/rules/bulk", response_model=BulkResult)
async def bulk_alert_rules(
    body: AlertRuleBulkAction,
    auth: OrgAdminDep,
    db: DbDep,
) -> BulkResult:
    """Enable, disable or delete several rules (review Wave 3.5 #18).

    Each id succeeds or fails on its own (unknown ids and other workspaces' rules fail
    with "not found"). Enable and disable are each other's inverse, so the UI applies
    them at once with undo; delete is permanent and confirmed first. Every change is
    written to the audit log in the same transaction.
    """
    workspace: Workspace = auth[0]
    user = auth[1]
    rows = {
        r.id: r
        for r in (
            await db.execute(
                select(AlertRule).where(
                    AlertRule.workspace_id == workspace.id, AlertRule.id.in_(body.ids)
                )
            )
        ).scalars()
    }
    updated: list[uuid.UUID] = []
    failed: list[BulkFailure] = []
    for rule_id in dict.fromkeys(body.ids):
        rule = rows.get(rule_id)
        if rule is None:
            failed.append(BulkFailure(id=rule_id, detail="Alert rule not found"))
            continue
        before = {"name": rule.name, "is_active": rule.is_active}
        if body.action == "delete":
            await db.delete(rule)
            after: dict[str, Any] | None = None
        else:
            target = body.action == "enable"
            if rule.is_active == target:
                updated.append(rule_id)
                continue
            rule.is_active = target
            after = {"name": rule.name, "is_active": target}
        await emit_audit_event(
            db,
            workspace.id,
            f"alert_rule.{'deleted' if body.action == 'delete' else 'updated'}",
            actor_user_id=getattr(user, "id", None),
            target_type="alert_rule",
            target_id=str(rule_id),
            before=before,
            after=after,
        )
        updated.append(rule_id)
    await db.commit()
    return BulkResult(action=body.action, updated=updated, failed=failed)


# ── Update / toggle rule ───────────────────────────────────────────────────────


@router.put("/rules/{rule_id}", response_model=AlertRuleResponse)
async def update_alert_rule(
    rule_id: uuid.UUID,
    body: AlertRuleUpdate,
    auth: OrgAdminDep,
    db: DbDep,
) -> AlertRuleResponse:
    workspace: Workspace = auth[0]
    rule = await db.get(AlertRule, rule_id)
    if rule is None or rule.workspace_id != workspace.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert rule not found")

    if body.name is not None:
        rule.name = body.name
    if body.metric is not None:
        rule.metric = body.metric
    if body.operator is not None:
        rule.operator = body.operator
    if body.threshold is not None:
        rule.threshold = body.threshold
    if body.window_minutes is not None:
        rule.window_minutes = body.window_minutes
    if body.is_active is not None:
        rule.is_active = body.is_active
    if "channel_id" in body.model_fields_set:
        rule.channel_id = body.channel_id
    if body.email_enabled is not None:
        rule.email_enabled = body.email_enabled

    await db.commit()
    await db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


# ── Delete rule ────────────────────────────────────────────────────────────────


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    auth: OrgAdminDep,
    db: DbDep,
) -> None:
    workspace: Workspace = auth[0]
    rule = await db.get(AlertRule, rule_id)
    if rule is None or rule.workspace_id != workspace.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert rule not found")
    await db.delete(rule)
    await db.commit()


# ── Alert history ──────────────────────────────────────────────────────────────


@router.get("/history", response_model=AlertHistoryList)
async def list_alert_history(
    auth: OrgAdminDep,
    db: DbDep,
    limit: int = Query(50, ge=1, le=200),
) -> AlertHistoryList:
    workspace: Workspace = auth[0]
    # Fetch firings ordered newest-first
    stmt = (
        select(AlertFiring, AlertRule.name.label("rule_name"))
        .join(AlertRule, AlertFiring.rule_id == AlertRule.id)
        .where(AlertFiring.workspace_id == workspace.id)
        .order_by(AlertFiring.fired_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    rows = result.all()

    items = [
        AlertFiringResponse(
            id=firing.id,
            rule_id=firing.rule_id,
            workspace_id=firing.workspace_id,
            fired_at=firing.fired_at,
            metric_value=firing.metric_value,
            resolved_at=firing.resolved_at,
            rule_name=rule_name,
        )
        for firing, rule_name in rows
    ]
    return AlertHistoryList(items=items)
