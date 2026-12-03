"""In-app notification centre: alert firings, guardrail alerts, budget breaches and
pending approvals (W2-D, extended in W3.5-C).

The feed is built from records that already exist, so there is no second copy of an
alert or approval to drift:

- ``alert``    one ``alert_firings`` row (last ``ALERT_WINDOW_DAYS`` days), titled
               from its rule. Shown to org admins, the role that can read
               ``/alerts/history``.
- ``approval`` one ``approvals`` row while it is ``pending``. Shown to workspace
               admins and above, the role that can list and decide approvals.
               Once decided it leaves the feed.
- ``guardrail`` one ``guardrail_alerts`` row (last ``ALERT_WINDOW_DAYS`` days): a block
               rate spike, error rate, latency or new-pattern alert. Shown to every
               workspace member, the audience of ``GET /guardrails/alerts``.
- ``budget``   one ``budget_breaches`` row (last ``ALERT_WINDOW_DAYS`` days) for a
               budget in this workspace. Shown to every workspace member, the audience
               of ``GET /budgets/{id}/breaches``.

``notification_reads`` stores which items a user has marked read. Ids in the API are
``"<kind>:<uuid>"``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core import deps
from runledger_api.models.alerts import AlertFiring, AlertRule
from runledger_api.models.approvals import Approval
from runledger_api.models.budgets import Budget, BudgetBreach
from runledger_api.models.guardrails import GuardrailAlert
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
    guardrails: bool = False
    budgets: bool = False

    @property
    def sources(self) -> list[str]:
        pairs = (
            ("alert", self.alerts),
            ("approval", self.approvals),
            ("guardrail", self.guardrails),
            ("budget", self.budgets),
        )
        return [k for k, ok in pairs if ok]


async def audience_for(db: AsyncSession, user: Any, workspace: Any) -> Audience:
    if getattr(user, "is_platform_admin", False):
        return Audience(alerts=True, approvals=True, guardrails=True, budgets=True)
    tu = await deps._get_tenant_user(user.id, workspace.tenant_id, db)
    if tu is not None and tu.role in deps._ORG_ADMIN_ROLES:
        return Audience(alerts=True, approvals=True, guardrails=True, budgets=True)
    wu = await deps._get_workspace_user(user.id, workspace.id, db)
    is_ws_admin = wu is not None and wu.role == WorkspaceRoleEnum.workspace_admin
    # Guardrail alerts and budget breaches are readable by any member of the workspace
    # (GET /guardrails/alerts, GET /budgets/{id}/breaches), so every member sees them.
    return Audience(alerts=False, approvals=is_ws_admin, guardrails=True, budgets=True)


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


GUARDRAIL_ALERT_LABELS = {
    "block_rate_spike": "block rate spike",
    "error_rate": "error rate",
    "latency_degradation": "latency degradation",
    "new_content_pattern": "new content pattern",
}

SCOPE_LABELS = {
    "workspace": "Workspace",
    "end_user": "End user",
    "feature_tag": "Feature tag",
    "app": "App",
    "access_group": "Access group",
    "api_key": "API key",
    "provider_profile": "Provider profile",
    "model": "Model",
}


def guardrail_item(alert: Any) -> dict[str, Any]:
    label = GUARDRAIL_ALERT_LABELS.get(str(alert.alert_type), str(alert.alert_type))
    if alert.description:
        body = str(alert.description)
    elif alert.metric_value is not None and alert.threshold_value is not None:
        body = f"{label} at {_fmt(alert.metric_value)} (threshold {_fmt(alert.threshold_value)})"
    else:
        body = f"Guardrail {label}."
    if alert.guardrail_name:
        body = f"{alert.guardrail_name}: {body}"
    if alert.status in ("resolved", "acknowledged"):
        severity = "resolved"
    elif alert.severity == "critical":
        severity = "critical"
    else:
        severity = "warning"
    return {
        "id": f"guardrail:{alert.id}",
        "kind": "guardrail",
        "source_id": alert.id,
        "title": f"Guardrail alert: {alert.title}",
        "body": body,
        "severity": severity,
        "href": "/guardrails?tab=alerts",
        "created_at": alert.created_at,
    }


def _money(value: Any) -> str:
    try:
        return f"${float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def budget_item(breach: Any, budget: Any) -> dict[str, Any]:
    scope = SCOPE_LABELS.get(str(budget.scope_type), str(budget.scope_type))
    target = f"{scope} {budget.scope_id}" if budget.scope_id else scope
    spend = (
        f"Spend {_money(breach.spend_at_breach_usd)} crossed"
        if breach.spend_at_breach_usd is not None
        else "Spend crossed"
    )
    action = f"; action: {breach.action_taken}" if breach.action_taken else ""
    href = f"/budgets?scope_type={quote(str(budget.scope_type))}"
    if budget.scope_id:
        href += f"&scope_id={quote(str(budget.scope_id), safe='')}"
    return {
        "id": f"budget:{breach.id}",
        "kind": "budget",
        "source_id": breach.id,
        "title": f"Budget breached: {target}",
        "body": f"{spend} the {_money(budget.limit_usd)} {budget.period_type} limit{action}.",
        "severity": "critical" if breach.action_taken == "block" else "warning",
        "href": href,
        "created_at": breach.occurred_at,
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
    since = (now or datetime.now(UTC)) - timedelta(days=ALERT_WINDOW_DAYS)
    if audience.alerts:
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
    if audience.guardrails:
        guardrail_alerts = (
            (
                await db.execute(
                    select(GuardrailAlert)
                    .where(
                        GuardrailAlert.workspace_id == workspace_id,
                        GuardrailAlert.created_at >= since,
                    )
                    .order_by(GuardrailAlert.created_at.desc())
                    .limit(MAX_ITEMS)
                )
            )
            .scalars()
            .all()
        )
        items.extend(guardrail_item(a) for a in guardrail_alerts)
    if audience.budgets:
        breaches = (
            await db.execute(
                select(BudgetBreach, Budget)
                .join(Budget, Budget.id == BudgetBreach.budget_id)
                .where(Budget.workspace_id == workspace_id, BudgetBreach.occurred_at >= since)
                .order_by(BudgetBreach.occurred_at.desc())
                .limit(MAX_ITEMS)
            )
        ).all()
        items.extend(budget_item(b, bud) for b, bud in breaches)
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
