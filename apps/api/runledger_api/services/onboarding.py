"""First-run checklist computed from real workspace data (W2-D).

Four steps take a new workspace from nothing to governed gateway traffic. None of
them can be ticked by hand: each is ``done`` only when the records it describes
exist, and ``evidence`` says which records counted.

1. ``connect_provider``  an active gateway route (alias -> provider/model).
2. ``first_request``     a request recorded by the gateway (``gateway_requests``).
3. ``set_budget``        an active budget.
4. ``add_policy``        an active tool policy or guardrail rule.

Defining the workflow itself is W1-F's wizard (``/workflows/new``); the checklist
reports whether one exists and links there instead of duplicating it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.agents import WorkflowDefinition
from runledger_api.models.budgets import Budget
from runledger_api.models.gateway import GatewayRequest, GatewayRoute
from runledger_api.models.guardrails import GuardrailRule
from runledger_api.models.tool_policies import ToolPolicy

WORKFLOW_WIZARD_HREF = "/workflows/new"


@dataclass
class ChecklistStep:
    key: str
    title: str
    description: str
    done: bool
    evidence: str
    href: str
    docs_path: str
    completed_at: datetime | None = None
    count: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


async def _count_and_first(db: AsyncSession, column: Any, ts: Any, *where: Any) -> tuple[int, Any]:
    row = (await db.execute(select(func.count(column), func.min(ts)).where(*where))).one()
    return int(row[0] or 0), row[1]


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


async def compute_checklist(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, Any]:
    ws = workspace_id

    route_count, route_first = await _count_and_first(
        db,
        GatewayRoute.id,
        GatewayRoute.created_at,
        GatewayRoute.workspace_id == ws,
        GatewayRoute.is_active.is_(True),
    )
    providers = sorted(
        {
            str(p)
            for p in (
                await db.execute(
                    select(GatewayRoute.provider)
                    .where(GatewayRoute.workspace_id == ws, GatewayRoute.is_active.is_(True))
                    .distinct()
                    .limit(10)
                )
            )
            .scalars()
            .all()
            if p
        }
    )
    request_count, request_first = await _count_and_first(
        db, GatewayRequest.id, GatewayRequest.created_at, GatewayRequest.workspace_id == ws
    )
    budget_count, budget_first = await _count_and_first(
        db, Budget.id, Budget.created_at, Budget.workspace_id == ws, Budget.is_active.is_(True)
    )
    tool_policy_count, tool_policy_first = await _count_and_first(
        db,
        ToolPolicy.id,
        ToolPolicy.created_at,
        ToolPolicy.workspace_id == ws,
        ToolPolicy.is_active.is_(True),
    )
    guardrail_count, guardrail_first = await _count_and_first(
        db,
        GuardrailRule.id,
        GuardrailRule.created_at,
        GuardrailRule.workspace_id == ws,
        GuardrailRule.status == "active",
    )
    workflow_count, _ = await _count_and_first(
        db,
        WorkflowDefinition.id,
        WorkflowDefinition.created_at,
        WorkflowDefinition.workspace_id == ws,
        WorkflowDefinition.status != "archived",
    )

    policy_count = tool_policy_count + guardrail_count
    policy_first = min((t for t in (tool_policy_first, guardrail_first) if t), default=None)

    steps = [
        ChecklistStep(
            key="connect_provider",
            title="Connect a provider",
            description="Add a gateway route that maps an alias to a provider model.",
            done=route_count > 0,
            evidence=(
                f"{_plural(route_count, 'active route')} ({', '.join(providers)})"
                if route_count
                else "No active gateway routes yet."
            ),
            href="/gateway?tab=routes",
            docs_path="gateway/providers.mdx",
            completed_at=route_first,
            count=route_count,
            meta={"providers": providers},
        ),
        ChecklistStep(
            key="first_request",
            title="Send your first request through the gateway",
            description="Point an OpenAI-compatible client at the gateway with an API key.",
            done=request_count > 0,
            evidence=(
                f"{_plural(request_count, 'gateway request')} recorded"
                if request_count
                else "The gateway has not recorded a request for this workspace."
            ),
            href=WORKFLOW_WIZARD_HREF,
            docs_path="gateway/overview.mdx",
            completed_at=request_first,
            count=request_count,
        ),
        ChecklistStep(
            key="set_budget",
            title="Set a budget",
            description="Cap spend for the workspace, a workflow's feature tag or an API key.",
            done=budget_count > 0,
            evidence=(
                f"{_plural(budget_count, 'active budget')}"
                if budget_count
                else "No active budgets yet."
            ),
            href="/budgets",
            docs_path="finops/budgets.mdx",
            completed_at=budget_first,
            count=budget_count,
        ),
        ChecklistStep(
            key="add_policy",
            title="Add a policy",
            description="Govern tool use or model traffic with a tool policy or guardrail.",
            done=policy_count > 0,
            evidence=(
                f"{_plural(tool_policy_count, 'tool policy', 'tool policies')}, "
                f"{_plural(guardrail_count, 'guardrail')} active"
                if policy_count
                else "No active tool policies or guardrails yet."
            ),
            href="/tool-registry",
            docs_path="governance/tool-governance.mdx",
            completed_at=policy_first,
            count=policy_count,
            meta={"tool_policies": tool_policy_count, "guardrails": guardrail_count},
        ),
    ]
    completed = sum(1 for s in steps if s.done)
    total = len(steps)
    return {
        "steps": [s.__dict__ for s in steps],
        "completed": completed,
        "total": total,
        "pct": round(completed * 100 / total),
        "workflow": {
            "defined": workflow_count > 0,
            "count": workflow_count,
            "wizard_href": WORKFLOW_WIZARD_HREF,
        },
    }
