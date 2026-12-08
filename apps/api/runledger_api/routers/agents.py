"""
Agent Registry, Lifecycle & Memory API.

Prefix: /agents
Auth: Bearer API key (workspace-scoped)

Endpoints
---------
POST   /agents                              Register an agent
GET    /agents                              List agents
GET    /agents/{id}                         Get agent detail
PUT    /agents/{id}                         Update agent
DELETE /agents/{id}                         Retire agent
GET    /agents/{id}/runs                    Runs attributed to the agent (agent_runs)
GET    /agents/{id}/stats                   Cost/performance from agent_runs + envelope
GET    /agents/{id}/preflight               Agent policy check: status, alias allow-list, envelope

POST   /agents/{id}/memory                  Store a memory
GET    /agents/{id}/memory                  List memories
GET    /agents/{id}/memory/stats            Memory usage stats
POST   /agents/{id}/memory/search           Search memories
GET    /agents/{id}/memory/audit            Memory audit log
PUT    /agents/{id}/memory/{key}            Update a memory
DELETE /agents/{id}/memory/{key}            Delete a memory
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

import sqlalchemy as sa
import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import get_current_workspace, require_workspace_writer
from runledger_api.core.pagination import SortDirQuery, sort_help, sort_order
from runledger_api.core.ratelimit import analytics_rate_limit, management_rate_limit
from runledger_api.models.agents import Agent, AgentMemory, AgentMemoryAudit
from runledger_api.models.events import AgentRun, ProviderCall, RunStatusEnum, ToolCall
from runledger_api.models.gateway import GatewayRoute
from runledger_api.models.tenant import Workspace
from runledger_api.routers.workflows import _run_summary
from runledger_api.schemas.agents import (
    AgentCreate,
    AgentEnvelopeStatus,
    AgentListResponse,
    AgentMemoryAuditListResponse,
    AgentMemoryAuditResponse,
    AgentMemoryCreate,
    AgentMemoryListResponse,
    AgentMemoryResponse,
    AgentMemorySearchRequest,
    AgentMemoryStats,
    AgentMemoryUpdate,
    AgentResponse,
    AgentStats,
    AgentUpdate,
    RunSummaryListResponse,
)
from runledger_api.services.agent_memory import ENC_PREFIXES, not_expired, open_value, seal_value
from runledger_api.services.agent_policy import evaluate_agent_policy

log = structlog.get_logger()
router = APIRouter(prefix="/agents", tags=["agents"])

DbDep = Annotated[AsyncSession, Depends(get_db)]
WorkspaceDep = Annotated[Workspace, Depends(get_current_workspace)]


def _agent_to_response(a: Agent) -> AgentResponse:
    return AgentResponse(
        id=a.id,
        workspace_id=a.workspace_id,
        name=a.name,
        description=a.description,
        agent_type=a.agent_type,
        owner=a.owner,
        default_model=a.default_model,
        default_tools=a.default_tools or [],
        budget_envelope=a.budget_envelope,
        allowed_aliases=list(a.allowed_aliases or []),
        status=a.status,
        config=a.config or {},
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


# Agent policy fields the gateway enforces (status, aliases, envelope) are audited: the
# gateway rule snapshot follows the audit log (W5-A).
_AGENT_AUDIT_FIELDS = (
    "name",
    "agent_type",
    "owner",
    "default_model",
    "budget_envelope",
    "allowed_aliases",
    "status",
)


async def _audit_agent(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    action: str,
    agent: Agent,
    before: dict[str, Any] | None,
) -> None:
    from runledger_api.services.admin_audit import (  # noqa: PLC0415
        audit_change,
        changed_only,
        snapshot,
    )

    after = snapshot(agent, _AGENT_AUDIT_FIELDS)
    if before is not None:
        before, after = changed_only(before, after)
    await audit_change(
        db,
        workspace_id,
        action,
        target_type="agent",
        target_id=agent.id,
        before=before,
        after=after,
    )


# ── CRUD ────────────────────────────────────────────────────────────────────


@router.post(
    "",
    response_model=AgentResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def create_agent(body: AgentCreate, ws: WorkspaceDep, db: DbDep) -> AgentResponse:
    await _validate_aliases(db, ws, body.allowed_aliases)
    agent = Agent(
        id=uuid.uuid4(),
        workspace_id=ws.id,
        name=body.name,
        description=body.description,
        agent_type=body.agent_type,
        owner=body.owner,
        default_model=body.default_model,
        default_tools=body.default_tools,
        budget_envelope=body.budget_envelope,
        allowed_aliases=body.allowed_aliases,
        status=body.status,
        config=body.config,
    )
    db.add(agent)
    await _audit_agent(db, ws.id, "agent.created", agent, None)
    await db.commit()
    await db.refresh(agent)
    return _agent_to_response(agent)


AGENT_SORTS: dict[str, Any] = {
    "name": Agent.name,
    "agent_type": Agent.agent_type,
    "status": Agent.status,
    "owner": Agent.owner,
    "default_model": Agent.default_model,
    "created_at": Agent.created_at,
    "updated_at": Agent.updated_at,
}


@router.get(
    "",
    response_model=AgentListResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def list_agents(
    ws: WorkspaceDep,
    db: DbDep,
    response: Response,
    agent_status: str | None = Query(None, alias="status"),
    agent_type: str | None = Query(None),
    q_text: str | None = Query(None, alias="q", max_length=200),
    api_key_id: uuid.UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    sort: Annotated[str | None, Query(description=sort_help(AGENT_SORTS))] = None,
    direction: SortDirQuery = "desc",
) -> AgentListResponse:
    """Agents in the workspace, newest first unless ``sort``/``dir`` say otherwise.
    The total is in the body and ``X-Total-Count``."""
    order = sort_order(sort, direction, AGENT_SORTS, [Agent.created_at.desc(), Agent.id], Agent.id)
    q = select(Agent).where(Agent.workspace_id == ws.id)
    count_q = select(func.count(Agent.id)).where(Agent.workspace_id == ws.id)

    if agent_status:
        q = q.where(Agent.status == agent_status)
        count_q = count_q.where(Agent.status == agent_status)
    if agent_type:
        q = q.where(Agent.agent_type == agent_type)
        count_q = count_q.where(Agent.agent_type == agent_type)
    if q_text:
        like = f"%{q_text.strip()}%"
        q = q.where(Agent.name.ilike(like))
        count_q = count_q.where(Agent.name.ilike(like))
    if api_key_id:
        run_sub = (
            select(AgentRun.agent_id)
            .where(AgentRun.workspace_id == ws.id, AgentRun.api_key_id == api_key_id)
            .distinct()
        )
        q = q.where(Agent.id.in_(run_sub))
        count_q = count_q.where(Agent.id.in_(run_sub))

    total = (await db.execute(count_q)).scalar() or 0
    response.headers["X-Total-Count"] = str(total)
    rows = (await db.execute(q.order_by(*order).offset(offset).limit(limit))).scalars().all()

    return AgentListResponse(
        agents=[_agent_to_response(a) for a in rows],
        total=total,
    )


@router.get(
    "/{agent_id}",
    response_model=AgentResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def get_agent(agent_id: uuid.UUID, ws: WorkspaceDep, db: DbDep) -> AgentResponse:
    result = await db.execute(
        select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id)
    )
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")
    return _agent_to_response(agent)


@router.put(
    "/{agent_id}",
    response_model=AgentResponse,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def update_agent(
    agent_id: uuid.UUID, body: AgentUpdate, ws: WorkspaceDep, db: DbDep
) -> AgentResponse:
    result = await db.execute(
        select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id)
    )
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")

    updates = body.model_dump(exclude_unset=True)
    if updates.get("allowed_aliases"):
        await _validate_aliases(db, ws, updates["allowed_aliases"])
    if "allowed_aliases" in updates and updates["allowed_aliases"] is None:
        updates["allowed_aliases"] = []
    from runledger_api.services.admin_audit import snapshot  # noqa: PLC0415

    before = snapshot(agent, _AGENT_AUDIT_FIELDS)
    for field, val in updates.items():
        setattr(agent, field, val)
    agent.updated_at = datetime.now(UTC)
    await _audit_agent(db, ws.id, "agent.updated", agent, before)

    await db.commit()
    await db.refresh(agent)
    return _agent_to_response(agent)


@router.delete(
    "/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def retire_agent(agent_id: uuid.UUID, ws: WorkspaceDep, db: DbDep) -> None:
    result = await db.execute(
        select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id)
    )
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")
    from runledger_api.services.admin_audit import snapshot  # noqa: PLC0415

    before = snapshot(agent, _AGENT_AUDIT_FIELDS)
    agent.status = "retired"
    agent.updated_at = datetime.now(UTC)
    await _audit_agent(db, ws.id, "agent.retired", agent, before)
    await db.commit()


# ── Agent Runs ──────────────────────────────────────────────────────────────


@router.get(
    "/{agent_id}/runs",
    response_model=RunSummaryListResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def list_agent_runs(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
    response: Response,
    run_status: str | None = Query(None, alias="status"),
    workflow_id: uuid.UUID | None = Query(None),
    api_key_id: uuid.UUID | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> RunSummaryListResponse:
    """Runs attributed to this agent (``agent_runs.agent_id``, set at ingest)."""
    await _agent_or_404(db, ws, agent_id)
    conds: list[Any] = [AgentRun.workspace_id == ws.id, AgentRun.agent_id == agent_id]
    if run_status:
        if run_status not in {s.value for s in RunStatusEnum}:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown run status")
        conds.append(AgentRun.status == RunStatusEnum(run_status))
    if workflow_id:
        conds.append(AgentRun.workflow_id == workflow_id)
    if api_key_id:
        conds.append(AgentRun.api_key_id == api_key_id)
    total = int((await db.execute(select(func.count(AgentRun.id)).where(*conds))).scalar() or 0)
    rows = (
        (
            await db.execute(
                select(AgentRun)
                .where(*conds)
                .order_by(AgentRun.started_at.desc(), AgentRun.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    response.headers["X-Total-Count"] = str(total)
    return RunSummaryListResponse(runs=[_run_summary(r) for r in rows], total=total)


# ── Agent Stats & envelope ─────────────────────────────────────────────────


async def _agent_or_404(db: AsyncSession, ws: Workspace, agent_id: uuid.UUID) -> Agent:
    agent = (
        await db.execute(select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id))
    ).scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")
    return agent


async def envelope_status(
    db: AsyncSession, agent: Agent, route_alias: str | None = None
) -> AgentEnvelopeStatus:
    """The agent preflight (status, alias allow-list, monthly envelope) as a response."""
    d = await evaluate_agent_policy(db, agent, route_alias=route_alias)
    return AgentEnvelopeStatus(
        agent_id=d.agent_id,
        envelope_usd=d.envelope_usd,
        spent_usd=d.spent_usd,
        remaining_usd=d.remaining_usd,
        period_start=d.period_start,
        allowed=d.allowed,
        reason=d.reason,
        reason_code=d.reason_code,  # type: ignore[arg-type]
        allowed_aliases=d.allowed_aliases,
    )


async def _validate_aliases(db: AsyncSession, ws: Workspace, aliases: list[str] | None) -> None:
    """Every allowed alias must be a gateway route in this workspace (no dead entries)."""
    if not aliases:
        return
    known = set(
        (
            await db.execute(
                select(GatewayRoute.alias)
                .where(GatewayRoute.workspace_id == ws.id, GatewayRoute.alias.in_(aliases))
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    missing = sorted(set(aliases) - known)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"No gateway route with alias {', '.join(repr(m) for m in missing)} in this workspace",
        )


@router.get(
    "/{agent_id}/preflight",
    response_model=AgentEnvelopeStatus,
    dependencies=[Depends(analytics_rate_limit)],
)
async def get_agent_preflight(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
    alias: str | None = Query(None, max_length=200, description="Route alias about to be called"),
) -> AgentEnvelopeStatus:
    """May this agent start a run (optionally on ``alias``)? Same decision the gateway
    makes for agent-tagged requests; the SDK calls it before starting an agent's run."""
    return await envelope_status(db, await _agent_or_404(db, ws, agent_id), alias)


@router.get(
    "/{agent_id}/stats",
    response_model=AgentStats,
    dependencies=[Depends(analytics_rate_limit)],
)
async def get_agent_stats(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
    days: int | None = Query(None, ge=1, le=365),
) -> AgentStats:
    agent = await _agent_or_404(db, ws, agent_id)
    conds: list[Any] = [AgentRun.workspace_id == ws.id, AgentRun.agent_id == agent_id]
    if days:
        conds.append(AgentRun.started_at >= datetime.now(UTC) - timedelta(days=days))
    agg = (
        await db.execute(
            select(
                func.count(AgentRun.id).label("total_runs"),
                func.count(AgentRun.id)
                .filter(AgentRun.status == RunStatusEnum.succeeded)
                .label("completed"),
                func.count(AgentRun.id)
                .filter(AgentRun.status == RunStatusEnum.failed)
                .label("failed"),
                func.coalesce(func.sum(AgentRun.total_cost_usd), 0).label("total_cost"),
                func.coalesce(
                    func.sum(
                        func.coalesce(AgentRun.total_input_tokens, 0)
                        + func.coalesce(AgentRun.total_output_tokens, 0)
                    ),
                    0,
                ).label("total_tokens"),
                func.avg(
                    func.extract("epoch", AgentRun.ended_at - AgentRun.started_at) * 1000
                ).label("avg_duration"),
                func.max(AgentRun.started_at).label("last_run"),
            ).where(*conds)
        )
    ).one()
    total_runs: int = agg.total_runs or 0
    completed: int = agg.completed or 0
    models = (
        (
            await db.execute(
                select(distinct(ProviderCall.model))
                .join(AgentRun, AgentRun.id == ProviderCall.run_id)
                .where(*conds)
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    tools = (
        (
            await db.execute(
                select(distinct(ToolCall.tool_name))
                .join(AgentRun, AgentRun.id == ToolCall.run_id)
                .where(*conds)
                .limit(50)
            )
        )
        .scalars()
        .all()
    )
    return AgentStats(
        agent_id=agent_id,
        window_days=days,
        total_runs=total_runs,
        completed_runs=completed,
        failed_runs=agg.failed or 0,
        total_cost=Decimal(str(agg.total_cost)),
        total_tokens=int(agg.total_tokens or 0),
        avg_duration_ms=float(agg.avg_duration) if agg.avg_duration is not None else None,
        success_rate=round(completed / total_runs, 4) if total_runs > 0 else None,
        last_run_at=agg.last_run,
        models_used=[m for m in models if m],
        tools_used=[t for t in tools if t],
        envelope=await envelope_status(db, agent),
    )


# ── Agent Memory ────────────────────────────────────────────────────────────

_PII_PATTERNS = [
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b",
    r"\b\d{3}[-.\s]?\d{2}[-.\s]?\d{4}\b",
    r"\b(?:\d{4}[-\s]?){3}\d{4}\b",
]

import re  # noqa: E402

_PII_RE = [re.compile(p) for p in _PII_PATTERNS]


def _detect_pii(text: str) -> bool:
    return any(p.search(text) for p in _PII_RE)


def _memory_to_response(m: AgentMemory) -> AgentMemoryResponse:
    return AgentMemoryResponse(
        id=m.id,
        workspace_id=m.workspace_id,
        agent_id=m.agent_id,
        key=m.key,
        value=open_value(m.value),
        memory_type=m.memory_type,
        metadata=m.metadata_ or {},
        size_bytes=m.size_bytes,
        access_count=m.access_count,
        has_pii=m.has_pii,
        retention_days=m.retention_days,
        expires_at=m.expires_at,
        last_accessed_at=m.last_accessed_at,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


async def _audit_log(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    agent_id: uuid.UUID,
    action: str,
    *,
    memory_id: uuid.UUID | None = None,
    key: str | None = None,
    details: dict | None = None,
) -> None:
    db.add(
        AgentMemoryAudit(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            agent_id=agent_id,
            memory_id=memory_id,
            action=action,
            key=key,
            details=details or {},
        )
    )


@router.post(
    "/{agent_id}/memory",
    response_model=AgentMemoryResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def store_memory(
    agent_id: uuid.UUID,
    body: AgentMemoryCreate,
    ws: WorkspaceDep,
    db: DbDep,
) -> AgentMemoryResponse:
    agent = (
        await db.execute(select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id))
    ).scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")

    has_pii = _detect_pii(body.value) or _detect_pii(body.key)
    size_bytes = len(body.value.encode("utf-8"))

    expires_at = None
    if body.retention_days:
        from datetime import timedelta  # noqa: PLC0415

        expires_at = datetime.now(UTC) + timedelta(days=body.retention_days)

    # Duplicate key: 409 unless the caller asked to upsert (review B-16).
    existing = (
        await db.execute(
            select(AgentMemory).where(
                AgentMemory.agent_id == agent_id,
                AgentMemory.workspace_id == ws.id,
                AgentMemory.key == body.key,
            )
        )
    ).scalar_one_or_none()
    if (
        existing is not None
        and existing.expires_at is not None
        and existing.expires_at <= datetime.now(UTC)
    ):
        await db.delete(existing)
        await db.flush()
        existing = None
    if existing is not None:
        if not body.upsert:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Memory key '{body.key}' already exists; PUT to update or pass upsert=true",
            )
        existing.value = seal_value(body.value, has_pii)
        existing.memory_type = body.memory_type
        existing.metadata_ = body.metadata
        existing.size_bytes = size_bytes
        existing.has_pii = has_pii
        existing.retention_days = body.retention_days
        existing.expires_at = expires_at
        existing.updated_at = datetime.now(UTC)
        await _audit_log(
            db,
            ws.id,
            agent_id,
            "upsert",
            memory_id=existing.id,
            key=body.key,
            details={"memory_type": body.memory_type, "size_bytes": size_bytes, "has_pii": has_pii},
        )
        await db.commit()
        await db.refresh(existing)
        return _memory_to_response(existing)

    mem = AgentMemory(
        id=uuid.uuid4(),
        workspace_id=ws.id,
        agent_id=agent_id,
        key=body.key,
        value=seal_value(body.value, has_pii),
        memory_type=body.memory_type,
        metadata_=body.metadata,
        size_bytes=size_bytes,
        has_pii=has_pii,
        retention_days=body.retention_days,
        expires_at=expires_at,
    )
    db.add(mem)
    await _audit_log(
        db,
        ws.id,
        agent_id,
        "store",
        memory_id=mem.id,
        key=body.key,
        details={"memory_type": body.memory_type, "size_bytes": size_bytes, "has_pii": has_pii},
    )
    await db.commit()
    await db.refresh(mem)
    return _memory_to_response(mem)


@router.get(
    "/{agent_id}/memory",
    response_model=AgentMemoryListResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def list_memories(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
    memory_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AgentMemoryListResponse:
    q = select(AgentMemory).where(
        AgentMemory.agent_id == agent_id, AgentMemory.workspace_id == ws.id, not_expired()
    )
    count_q = select(func.count(AgentMemory.id)).where(
        AgentMemory.agent_id == agent_id, AgentMemory.workspace_id == ws.id, not_expired()
    )
    if memory_type:
        q = q.where(AgentMemory.memory_type == memory_type)
        count_q = count_q.where(AgentMemory.memory_type == memory_type)

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        (await db.execute(q.order_by(AgentMemory.updated_at.desc()).offset(offset).limit(limit)))
        .scalars()
        .all()
    )
    return AgentMemoryListResponse(
        memories=[_memory_to_response(m) for m in rows],
        total=total,
    )


@router.put(
    "/{agent_id}/memory/{key:path}",
    response_model=AgentMemoryResponse,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def update_memory(
    agent_id: uuid.UUID,
    key: str,
    body: AgentMemoryUpdate,
    ws: WorkspaceDep,
    db: DbDep,
) -> AgentMemoryResponse:
    mem = (
        await db.execute(
            select(AgentMemory).where(
                AgentMemory.agent_id == agent_id,
                AgentMemory.workspace_id == ws.id,
                AgentMemory.key == key,
            )
        )
    ).scalar_one_or_none()
    if not mem:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")

    updates = body.model_dump(exclude_unset=True)
    if "value" in updates and updates["value"] is not None:
        mem.has_pii = _detect_pii(updates["value"]) or _detect_pii(mem.key)
        mem.value = seal_value(updates["value"], mem.has_pii)
        mem.size_bytes = len(updates["value"].encode("utf-8"))
    if "memory_type" in updates and updates["memory_type"] is not None:
        mem.memory_type = updates["memory_type"]
    if "metadata" in updates and updates["metadata"] is not None:
        mem.metadata_ = updates["metadata"]
    if "retention_days" in updates:
        mem.retention_days = updates["retention_days"]
        if updates["retention_days"]:
            from datetime import timedelta  # noqa: PLC0415

            mem.expires_at = datetime.now(UTC) + timedelta(days=updates["retention_days"])
        else:
            mem.expires_at = None

    mem.updated_at = datetime.now(UTC)
    await _audit_log(
        db,
        ws.id,
        agent_id,
        "update",
        memory_id=mem.id,
        key=key,
        # Never copy the value into the audit trail (it may hold PII).
        details={k: str(v) for k, v in updates.items() if k != "value"},
    )
    await db.commit()
    await db.refresh(mem)
    return _memory_to_response(mem)


@router.delete(
    "/{agent_id}/memory/{key:path}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_workspace_writer), Depends(management_rate_limit)],
)
async def delete_memory(
    agent_id: uuid.UUID,
    key: str,
    ws: WorkspaceDep,
    db: DbDep,
) -> None:
    mem = (
        await db.execute(
            select(AgentMemory).where(
                AgentMemory.agent_id == agent_id,
                AgentMemory.workspace_id == ws.id,
                AgentMemory.key == key,
            )
        )
    ).scalar_one_or_none()
    if not mem:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")

    await _audit_log(
        db,
        ws.id,
        agent_id,
        "delete",
        memory_id=mem.id,
        key=key,
        details={"memory_type": mem.memory_type, "size_bytes": mem.size_bytes},
    )
    await db.delete(mem)
    await db.commit()


@router.post(
    "/{agent_id}/memory/search",
    response_model=AgentMemoryListResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def search_memories(
    agent_id: uuid.UUID,
    body: AgentMemorySearchRequest,
    ws: WorkspaceDep,
    db: DbDep,
) -> AgentMemoryListResponse:
    q = select(AgentMemory).where(
        AgentMemory.agent_id == agent_id,
        AgentMemory.workspace_id == ws.id,
        not_expired(),
    )
    if body.memory_type:
        q = q.where(AgentMemory.memory_type == body.memory_type)

    # Encrypted (PII) values are matched by key only.
    pattern = f"%{body.query}%"
    q = q.where(
        sa.or_(
            AgentMemory.key.ilike(pattern),
            sa.and_(
                *(~AgentMemory.value.startswith(prefix) for prefix in ENC_PREFIXES),
                AgentMemory.value.ilike(pattern),
            ),
        )
    )
    rows = (
        (await db.execute(q.order_by(AgentMemory.access_count.desc()).limit(body.limit)))
        .scalars()
        .all()
    )

    # Bump access counts
    for m in rows:
        m.access_count += 1
        m.last_accessed_at = datetime.now(UTC)
    if rows:
        await db.commit()

    return AgentMemoryListResponse(
        memories=[_memory_to_response(m) for m in rows],
        total=len(rows),
    )


@router.get(
    "/{agent_id}/memory/stats",
    response_model=AgentMemoryStats,
    dependencies=[Depends(analytics_rate_limit)],
)
async def memory_stats(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
) -> AgentMemoryStats:
    agent = (
        await db.execute(select(Agent).where(Agent.id == agent_id, Agent.workspace_id == ws.id))
    ).scalar_one_or_none()
    if not agent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Agent not found")

    # Totals
    agg = (
        await db.execute(
            select(
                func.count(AgentMemory.id).label("total"),
                func.coalesce(func.sum(AgentMemory.size_bytes), 0).label("total_size"),
                func.count(AgentMemory.id).filter(AgentMemory.has_pii.is_(True)).label("pii_count"),
                func.count(AgentMemory.id)
                .filter(AgentMemory.expires_at < func.now())
                .label("expired"),
            ).where(AgentMemory.agent_id == agent_id, AgentMemory.workspace_id == ws.id)
        )
    ).one()

    # By type
    type_rows = (
        await db.execute(
            select(AgentMemory.memory_type, func.count(AgentMemory.id))
            .where(AgentMemory.agent_id == agent_id, AgentMemory.workspace_id == ws.id)
            .group_by(AgentMemory.memory_type)
        )
    ).all()
    by_type = {row[0]: row[1] for row in type_rows}

    # Most accessed
    top = (
        (
            await db.execute(
                select(AgentMemory)
                .where(AgentMemory.agent_id == agent_id, AgentMemory.workspace_id == ws.id)
                .order_by(AgentMemory.access_count.desc())
                .limit(5)
            )
        )
        .scalars()
        .all()
    )

    return AgentMemoryStats(
        agent_id=agent_id,
        total_memories=agg.total or 0,
        total_size_bytes=agg.total_size or 0,
        by_type=by_type,
        pii_count=agg.pii_count or 0,
        expired_count=agg.expired or 0,
        most_accessed=[_memory_to_response(m) for m in top],
    )


@router.get(
    "/{agent_id}/memory/audit",
    response_model=AgentMemoryAuditListResponse,
    dependencies=[Depends(analytics_rate_limit)],
)
async def memory_audit_log(
    agent_id: uuid.UUID,
    ws: WorkspaceDep,
    db: DbDep,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AgentMemoryAuditListResponse:
    count_q = select(func.count(AgentMemoryAudit.id)).where(
        AgentMemoryAudit.agent_id == agent_id, AgentMemoryAudit.workspace_id == ws.id
    )
    total = (await db.execute(count_q)).scalar() or 0

    rows = (
        (
            await db.execute(
                select(AgentMemoryAudit)
                .where(
                    AgentMemoryAudit.agent_id == agent_id, AgentMemoryAudit.workspace_id == ws.id
                )
                .order_by(AgentMemoryAudit.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )

    return AgentMemoryAuditListResponse(
        events=[
            AgentMemoryAuditResponse(
                id=e.id,
                workspace_id=e.workspace_id,
                agent_id=e.agent_id,
                memory_id=e.memory_id,
                action=e.action,
                key=e.key,
                details=e.details or {},
                actor=e.actor,
                created_at=e.created_at,
            )
            for e in rows
        ],
        total=total,
    )
