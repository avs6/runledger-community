"""In-app notification centre: alert firings and pending approvals (W2-D).

The feed is built from records that already exist, so there is no second copy of an
alert or approval to drift:

- ``alert``    one ``alert_firings`` row (last ``ALERT_WINDOW_DAYS`` days), titled
               from its rule. Shown to org admins, the role that can read
               ``/alerts/history``.
- ``approval`` one ``approvals`` row while it is ``pending``. Shown to workspace
               admins and above, the role that can list and decide approvals.
               Once decided it leaves the feed.

``notification_reads`` stores which items a user has marked read. Ids in the API are
``"<kind>:<uuid>"``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core import deps
from runledger_api.models.alerts import AlertFiring, AlertRule
from runledger_api.models.approvals import Approval
from runledger_api.models.notifications import NOTIFICATION_KINDS, NotificationRead
from runledger_api.models.tenant import WorkspaceRoleEnum

ALERT_WINDOW_DAYS = 30
MAX_ITEMS = 200

_OPERATOR = {"gt": ">", "lt": "<"}

APPROVAL_LABELS = {
    "budget_increase": "Budget increase",
    "prompt_promote": "Prompt promotion",
    "tool_allow": "Tool allow",
    "capture_policy_full": "Full payload capture",
    "shadow_routing": "Shadow routing",
}


@dataclass(frozen=True)
class Audience:
    """Which sources this user may see (mirrors the roles on the source routers)."""

    alerts: bool
    approvals: bool

    @property
    def sources(self) -> list[str]:
        return [k for k, ok in (("alert", self.alerts), ("approval", self.approvals)) if ok]


async def audience_for(db: AsyncSession, user: Any, workspace: Any) -> Audience:
    if getattr(user, "is_platform_admin", False):
        return Audience(alerts=True, approvals=True)
    tu = await deps._get_tenant_user(user.id, workspace.tenant_id, db)
    if tu is not None and tu.role in deps._ORG_ADMIN_ROLES:
        return Audience(alerts=True, approvals=True)
    wu = await deps._get_workspace_user(user.id, workspace.id, db)
    is_ws_admin = wu is not None and wu.role == WorkspaceRoleEnum.workspace_admin
    return Audience(alerts=False, approvals=is_ws_admin)


def parse_id(value: str) -> tuple[str, uuid.UUID]:
    """``"alert:<uuid>"`` -> (``"alert"``, UUID). Raises ValueError when malformed."""
    kind, sep, raw = value.partition(":")
    if not sep or kind not in NOTIFICATION_KINDS:
        raise ValueError(f"Unknown notification id: {value!r}")
    return kind, uuid.UUID(raw)


def _fmt(value: Any) -> str:
    try:
        return f"{float(value):.4g}"
    except (TypeError, ValueError):
        return str(value)


def alert_item(firing: Any, rule: Any) -> dict[str, Any]:
    op = _OPERATOR.get(str(rule.operator), str(rule.operator))
    return {
        "id": f"alert:{firing.id}",
        "kind": "alert",
        "source_id": firing.id,
        "title": f"Alert fired: {rule.name}",
        "body": f"{rule.metric} was {_fmt(firing.metric_value)} ({op} {_fmt(rule.threshold)})",
        "severity": "resolved" if firing.resolved_at else "warning",
        "href": "/alert-rules",
        "created_at": firing.fired_at,
    }


def approval_item(approval: Any) -> dict[str, Any]:
    label = APPROVAL_LABELS.get(str(approval.request_type), str(approval.request_type))
    who = f" from {approval.requested_by}" if approval.requested_by else ""
    return {
        "id": f"approval:{approval.id}",
        "kind": "approval",
        "source_id": approval.id,
        "title": f"Approval pending: {label}",
        "body": f"{label} request{who} is waiting for a decision.",
        "severity": "action",
        "href": f"/approvals?id={approval.id}",
        "created_at": approval.created_at,
    }


async def _read_set(
    db: AsyncSession, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> dict[tuple[str, uuid.UUID], datetime]:
    rows = (
        await db.execute(
            select(
                NotificationRead.kind, NotificationRead.source_id, NotificationRead.read_at
            ).where(
                NotificationRead.user_id == user_id,
                NotificationRead.workspace_id == workspace_id,
            )
        )
    ).all()
    return {(str(r[0]), r[1]): r[2] for r in rows}


async def feed_items(
    db: AsyncSession, workspace_id: uuid.UUID, audience: Audience, *, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Every notification this audience can see, newest first (read state not applied)."""
    items: list[dict[str, Any]] = []
    if audience.alerts:
        since = (now or datetime.now(UTC)) - timedelta(days=ALERT_WINDOW_DAYS)
        rows = (
            await db.execute(
                select(AlertFiring, AlertRule)
                .join(AlertRule, AlertRule.id == AlertFiring.rule_id)
                .where(AlertFiring.workspace_id == workspace_id, AlertFiring.fired_at >= since)
                .order_by(AlertFiring.fired_at.desc())
                .limit(MAX_ITEMS)
            )
        ).all()
        items.extend(alert_item(f, r) for f, r in rows)
    if audience.approvals:
        approvals = (
            (
                await db.execute(
                    select(Approval)
                    .where(Approval.workspace_id == workspace_id, Approval.status == "pending")
                    .order_by(Approval.created_at.desc())
                    .limit(MAX_ITEMS)
                )
            )
            .scalars()
            .all()
        )
        items.extend(approval_item(a) for a in approvals)
    items.sort(key=lambda i: i["created_at"], reverse=True)
    return items[:MAX_ITEMS]


async def list_notifications(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    audience: Audience,
    *,
    unread_only: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    items = await feed_items(db, workspace_id, audience)
    reads = await _read_set(db, user_id, workspace_id)
    for item in items:
        read_at = reads.get((item["kind"], item["source_id"]))
        item["read"] = read_at is not None
        item["read_at"] = read_at
    unread = sum(1 for i in items if not i["read"])
    visible = [i for i in items if not (unread_only and i["read"])]
    return {
        "items": visible[:limit],
        "total": len(visible),
        "unread": unread,
        "sources": audience.sources,
    }


async def mark_read(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    keys: list[tuple[str, uuid.UUID]],
) -> int:
    """Record read state for ``keys``; already-read items are left as they were."""
    if not keys:
        return 0
    rows = [
        {
            "id": uuid.uuid4(),
            "workspace_id": workspace_id,
            "user_id": user_id,
            "kind": kind,
            "source_id": source_id,
        }
        for kind, source_id in dict.fromkeys(keys)
    ]
    stmt = pg_insert(NotificationRead).values(rows)
    stmt = stmt.on_conflict_do_nothing(constraint="uq_notification_reads_source")
    await db.execute(stmt)
    await db.commit()
    return len(rows)


async def mark_unread(
    db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, key: tuple[str, uuid.UUID]
) -> None:
    await db.execute(
        delete(NotificationRead).where(
            NotificationRead.workspace_id == workspace_id,
            NotificationRead.user_id == user_id,
            NotificationRead.kind == key[0],
            NotificationRead.source_id == key[1],
        )
    )
    await db.commit()
