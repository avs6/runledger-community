"""The gateway decision engine switch (W5-B): which engine decides a workspace's
gateway requests, and the shadow / fallback numbers that justify the switch.

This is one setting per workspace, not a managed entity: there is a read and an update,
and no create or delete. Rolling back is an update to ``python`` (or ``shadow``), which
gateway-rs picks up from the republished snapshot without a redeploy.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from runledger_api.core.redis import get_redis
from runledger_api.services import gateway_engine
from runledger_api.services.audit import emit_audit_event

from .gateway_shared import DbDep, OrgAdminDep, WorkspaceDep

router = APIRouter()


class GatewayEngineUpdate(BaseModel):
    engine: Literal["python", "shadow", "rust"]
    # Switch to rust without shadow evidence (e.g. an internal test workspace).
    force: bool = False


class GatewayEngineResponse(BaseModel):
    workspace_id: str
    engine: str
    engines: list[str]
    stats: dict[str, Any]


async def _response(workspace_id: Any, engine: str) -> GatewayEngineResponse:
    redis = await get_redis()
    return GatewayEngineResponse(
        workspace_id=str(workspace_id),
        engine=engine,
        engines=list(gateway_engine.ENGINES),
        stats=await gateway_engine.engine_stats(redis, workspace_id),
    )


@router.get("/engine", response_model=GatewayEngineResponse)
async def get_gateway_engine(workspace: WorkspaceDep) -> GatewayEngineResponse:
    """The workspace's decision engine and its shadow / fallback statistics."""
    return await _response(workspace.id, workspace.gateway_decision_engine)


@router.put("/engine", response_model=GatewayEngineResponse)
async def update_gateway_engine(
    body: GatewayEngineUpdate, auth: OrgAdminDep, db: DbDep
) -> GatewayEngineResponse:
    """Switch the workspace's decision engine. ``rust`` needs shadow evidence (compared
    traffic and no mismatch over the last 7 days) unless ``force`` is set."""
    workspace, user, _ = auth
    before = workspace.gateway_decision_engine
    if body.engine != before:
        stats = await gateway_engine.engine_stats(await get_redis(), workspace.id)
        problem = gateway_engine.switch_problem(body.engine, stats)
        if problem and not body.force:
            raise HTTPException(status.HTTP_409_CONFLICT, problem)
        workspace.gateway_decision_engine = body.engine
        await emit_audit_event(
            db,
            workspace.id,
            "gateway_engine.updated",
            actor_user_id=user.id,
            target_type="workspace",
            target_id=str(workspace.id),
            before={"engine": before},
            after={"engine": body.engine, "forced": bool(problem and body.force)},
        )
        await db.commit()
    return await _response(workspace.id, workspace.gateway_decision_engine)
