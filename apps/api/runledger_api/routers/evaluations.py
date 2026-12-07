"""
Evaluations API — quality score CRUD + evaluator management.

Prefix: /evaluations
Auth: Bearer API key (workspace-scoped)

Endpoints
---------
POST /evaluations/scores               Submit a quality score
GET  /evaluations/scores               List scores with optional filters
POST /evaluations/evaluators           Create an evaluator
GET  /evaluations/evaluators           List evaluators
GET  /evaluations/evaluators/{id}      Get a single evaluator
PUT  /evaluations/evaluators/{id}      Update an evaluator
DELETE /evaluations/evaluators/{id}    Delete an evaluator
POST /evaluations/evaluators/{id}/run  Trigger a batch evaluation run

LLM judges are gateway-backed (review B-09): ``model`` must be a gateway route
alias, the RunLedger key the judge uses is write-only (``gateway_api_key`` in,
stored as an encrypted ``gateway_key_ref``, never returned), provider keys and
``base_url`` are rejected, and creating or changing a judge needs a workspace admin.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import (
    _session_owner,
    get_current_workspace,
    require_workspace_admin,
    require_workspace_writer,
)
from runledger_api.core.pagination import (
    PageDep,
    SortDirQuery,
    ilike_any,
    paginate,
    sort_help,
    sort_order,
)
from runledger_api.core.ratelimit import management_rate_limit
from runledger_api.models.evaluators import Evaluator
from runledger_api.models.scores import ScoreEvent
from runledger_api.models.tenant import Workspace
from runledger_api.schemas.evaluators import (
    EvaluatorCreate,
    EvaluatorList,
    EvaluatorResponse,
    EvaluatorRunRequest,
    EvaluatorRunResult,
    EvaluatorUpdate,
)
from runledger_api.schemas.scores import ScoreCreate, ScoreList, ScoreResponse
from runledger_api.services import gateway_client
from runledger_api.services.evaluators import normalize_judge_config, public_config

router = APIRouter(
    prefix="/evaluations",
    tags=["evaluations"],
    dependencies=[Depends(management_rate_limit)],
)
log = structlog.get_logger()

WorkspaceDep = Annotated[Workspace, Depends(get_current_workspace)]
DbDep = Annotated[AsyncSession, Depends(get_db)]


def _evaluator_response(ev: Evaluator) -> EvaluatorResponse:
    resp = EvaluatorResponse.model_validate(ev)
    resp.config = public_config(ev.type, ev.config or {})
    return resp


async def _require_admin_for_judge(
    request: Request, db: AsyncSession, workspace: Workspace
) -> None:
    """Judges spend money through the gateway with a stored key: workspace admins only."""
    api_key = getattr(request.state, "api_key", None)
    user = getattr(request.state, "session_user", None)
    if user is None and api_key is not None and api_key.is_session:
        user = await _session_owner(api_key, db)
    if user is None:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Creating or changing an LLM judge needs a workspace admin (dashboard session)",
        )
    await require_workspace_admin(workspace_user=(workspace, user), db=db)


async def _validated_judge_config(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    config: dict,
    existing: dict | None = None,
) -> dict:
    try:
        cfg = normalize_judge_config(config, existing)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    aliases = {a["alias"] for a in await gateway_client.list_route_aliases(db, workspace_id)}
    if cfg["model"] not in aliases:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Judge model '{cfg['model']}' is not an active gateway route alias in this workspace",
        )
    return cfg


# ── Scores ────────────────────────────────────────────────────────────────────


@router.post(
    "/scores",
    response_model=ScoreResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_writer)],
)
async def create_score(
    body: ScoreCreate,
    workspace: WorkspaceDep,
    db: DbDep,
) -> ScoreResponse:
    """Submit a quality score for a run, span, session, or end-user."""
    score = ScoreEvent(
        workspace_id=workspace.id,
        run_id=body.run_id,
        span_id=body.span_id,
        session_id=body.session_id,
        end_user_id=body.end_user_id,
        name=body.name,
        value=body.value,
        label=body.label,
        source=body.source,
        confidence=body.confidence,
        evidence=body.evidence,
    )
    db.add(score)
    await db.flush()
    await db.commit()
    await db.refresh(score)
    log.info("score_created", workspace_id=str(workspace.id), name=body.name, value=str(body.value))
    return ScoreResponse.model_validate(score)


SCORE_SORTS: dict[str, Any] = {
    "created_at": ScoreEvent.created_at,
    "name": ScoreEvent.name,
    "value": ScoreEvent.value,
    "source": ScoreEvent.source,
    "label": ScoreEvent.label,
}


@router.get("/scores", response_model=ScoreList)
async def list_scores(
    workspace: WorkspaceDep,
    db: DbDep,
    response: Response,
    run_id: Annotated[uuid.UUID | None, Query()] = None,
    name: Annotated[str | None, Query()] = None,
    source: Annotated[str | None, Query()] = None,
    from_dt: Annotated[str | None, Query(alias="from")] = None,
    to_dt: Annotated[str | None, Query(alias="to")] = None,
    access_group_id: Annotated[str | None, Query()] = None,
    api_key_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[
        str | None,
        Query(max_length=200, description="Part of the score name, label, source or end user"),
    ] = None,
    sort: Annotated[str | None, Query(description=sort_help(SCORE_SORTS))] = None,
    direction: SortDirQuery = "desc",
) -> ScoreList:
    """List quality scores for the workspace with optional filters, newest first unless
    ``sort``/``dir`` say otherwise. Paged with ``limit``/``offset``; the total matching
    count is in ``X-Total-Count``."""
    from datetime import UTC, datetime

    stmt = select(ScoreEvent).where(ScoreEvent.workspace_id == workspace.id)

    if run_id is not None:
        stmt = stmt.where(ScoreEvent.run_id == run_id)
    if name is not None:
        stmt = stmt.where(ScoreEvent.name == name)
    if source is not None:
        stmt = stmt.where(ScoreEvent.source == source)
    if from_dt is not None:
        try:
            t_from = datetime.fromisoformat(from_dt)
        except ValueError:
            t_from = datetime.now(UTC)
        stmt = stmt.where(ScoreEvent.created_at >= t_from)
    if to_dt is not None:
        try:
            t_to = datetime.fromisoformat(to_dt)
        except ValueError:
            t_to = datetime.now(UTC)
        stmt = stmt.where(ScoreEvent.created_at < t_to)
    if access_group_id:
        import uuid as _uuid

        from runledger_api.models.access_groups import AccessGroupMember

        member_rows = (
            (
                await db.execute(
                    select(AccessGroupMember.user_id).where(
                        AccessGroupMember.group_id == _uuid.UUID(access_group_id)
                    )
                )
            )
            .scalars()
            .all()
        )
        member_ids = [str(uid) for uid in member_rows]
        stmt = stmt.where(ScoreEvent.end_user_id.in_(member_ids))
    if api_key_id:
        import uuid as _uuid

        from runledger_api.models.events import AgentRun

        run_ids_sub = select(AgentRun.id).where(
            AgentRun.workspace_id == workspace.id,
            AgentRun.api_key_id == _uuid.UUID(api_key_id),
        )
        stmt = stmt.where(ScoreEvent.run_id.in_(run_ids_sub))

    search = ilike_any(
        q, ScoreEvent.name, ScoreEvent.label, ScoreEvent.source, ScoreEvent.end_user_id
    )
    if search is not None:
        stmt = stmt.where(search)
    order = sort_order(
        sort, direction, SCORE_SORTS, [ScoreEvent.created_at.desc(), ScoreEvent.id], ScoreEvent.id
    )
    total = (await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)
    stmt = stmt.order_by(*order).limit(limit).offset(offset)
    result = await db.execute(stmt)
    items = result.scalars().all()
    return ScoreList(items=[ScoreResponse.model_validate(s) for s in items])


# ── Evaluators ────────────────────────────────────────────────────────────────


@router.post(
    "/evaluators",
    response_model=EvaluatorResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_workspace_writer)],
)
async def create_evaluator(
    body: EvaluatorCreate,
    request: Request,
    workspace: WorkspaceDep,
    db: DbDep,
) -> EvaluatorResponse:
    """Create a new evaluator (llm_judge or rule)."""
    config = dict(body.config)
    if body.type == "llm_judge":
        await _require_admin_for_judge(request, db, workspace)
        config = await _validated_judge_config(db, workspace.id, config)
    ev = Evaluator(
        workspace_id=workspace.id,
        name=body.name,
        description=body.description,
        type=body.type,
        config=config,
    )
    db.add(ev)
    await db.flush()
    await db.commit()
    await db.refresh(ev)
    log.info("evaluator_created", workspace_id=str(workspace.id), name=body.name, type=body.type)
    return _evaluator_response(ev)


@router.get("/evaluators", response_model=EvaluatorList)
async def list_evaluators(
    workspace: WorkspaceDep,
    db: DbDep,
    page: PageDep,
    response: Response,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
) -> EvaluatorList:
    """List evaluators for the workspace."""
    stmt = select(Evaluator).where(Evaluator.workspace_id == workspace.id)
    if status_filter:
        stmt = stmt.where(Evaluator.status == status_filter)
    stmt = stmt.order_by(Evaluator.created_at.desc(), Evaluator.id)
    items = await paginate(db, stmt, page, response)
    return EvaluatorList(items=[_evaluator_response(e) for e in items])


@router.get("/evaluators/{evaluator_id}", response_model=EvaluatorResponse)
async def get_evaluator(
    evaluator_id: uuid.UUID,
    workspace: WorkspaceDep,
    db: DbDep,
) -> EvaluatorResponse:
    """Get a single evaluator."""
    result = await db.execute(
        select(Evaluator).where(
            Evaluator.id == evaluator_id,
            Evaluator.workspace_id == workspace.id,
        )
    )
    ev = result.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="Evaluator not found")
    return _evaluator_response(ev)


@router.put(
    "/evaluators/{evaluator_id}",
    response_model=EvaluatorResponse,
    dependencies=[Depends(require_workspace_writer)],
)
async def update_evaluator(
    evaluator_id: uuid.UUID,
    body: EvaluatorUpdate,
    request: Request,
    workspace: WorkspaceDep,
    db: DbDep,
) -> EvaluatorResponse:
    """Update an evaluator's name, description, config, or status."""
    result = await db.execute(
        select(Evaluator).where(
            Evaluator.id == evaluator_id,
            Evaluator.workspace_id == workspace.id,
        )
    )
    ev = result.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="Evaluator not found")

    if body.name is not None:
        ev.name = body.name
    if body.description is not None:
        ev.description = body.description
    if body.config is not None:
        if ev.type == "llm_judge":
            await _require_admin_for_judge(request, db, workspace)
            ev.config = await _validated_judge_config(db, workspace.id, body.config, ev.config)
        else:
            # A masked secret means "keep the stored value" (review B-09).
            from runledger_api.core.secrets import merge_config  # noqa: PLC0415

            ev.config = merge_config(body.config, ev.config)
    if body.status is not None:
        ev.status = body.status

    await db.commit()
    await db.refresh(ev)
    return _evaluator_response(ev)


@router.delete(
    "/evaluators/{evaluator_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_workspace_writer)],
)
async def delete_evaluator(
    evaluator_id: uuid.UUID,
    workspace: WorkspaceDep,
    db: DbDep,
) -> None:
    """Delete an evaluator."""
    result = await db.execute(
        select(Evaluator).where(
            Evaluator.id == evaluator_id,
            Evaluator.workspace_id == workspace.id,
        )
    )
    ev = result.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="Evaluator not found")
    await db.delete(ev)
    await db.commit()


@router.post(
    "/evaluators/{evaluator_id}/run",
    response_model=EvaluatorRunResult,
    dependencies=[Depends(require_workspace_writer)],
)
async def run_evaluator(
    evaluator_id: uuid.UUID,
    body: EvaluatorRunRequest,
    request: Request,
    workspace: WorkspaceDep,
    db: DbDep,
) -> EvaluatorRunResult:
    """
    Trigger a batch evaluation run.

    By default this queues a Celery task (judge calls use the evaluator's stored key
    ref) and returns ``queued=true``. With ``wait=true`` it scores in the request,
    sending judge calls through the gateway with the caller's key, and returns the
    real counts.
    """
    # Verify evaluator belongs to this workspace
    result = await db.execute(
        select(Evaluator).where(
            Evaluator.id == evaluator_id,
            Evaluator.workspace_id == workspace.id,
        )
    )
    ev = result.scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=404, detail="Evaluator not found")

    if body.wait:
        from runledger_api.workers.evaluators import evaluate_batch

        counts = await evaluate_batch(
            db,
            ev,
            list(body.run_ids) if body.run_ids else None,
            body.limit,
            authorization=gateway_client.bearer_from_headers(request.headers),
        )
        return EvaluatorRunResult(evaluator_id=evaluator_id, queued=False, **counts)

    from runledger_api.workers.evaluators import batch_evaluate

    run_id_strs = [str(r) for r in body.run_ids] if body.run_ids else None
    batch_evaluate.delay(str(evaluator_id), run_id_strs, body.limit)

    log.info(
        "evaluator_run_queued",
        evaluator_id=str(evaluator_id),
        workspace_id=str(workspace.id),
        run_ids=run_id_strs,
    )
    return EvaluatorRunResult(
        evaluator_id=evaluator_id,
        evaluated=0,
        scores_created=0,
        errors=0,
        queued=True,
    )
