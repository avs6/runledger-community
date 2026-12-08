from __future__ import annotations

import hashlib
import hmac
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.config import settings
from runledger_api.models.gateway import (
    GatewayRequest,
    GatewayRoute,
)
from runledger_api.models.tenant import Workspace
from runledger_api.services import kafka_export

VALID_GATEWAY_RUNTIME_EVENT_TYPES = {
    "gateway.request.completed",
    "gateway.request.rejected",
    "gateway.enforcement.applied",
    "gateway.route.health",
}


def verify_gateway_runtime_signature(
    *,
    workspace_id: str,
    timestamp: str,
    body: bytes,
    signature: str,
) -> None:
    try:
        ts = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid runtime event timestamp") from exc
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    if abs(datetime.now(UTC) - ts) > timedelta(minutes=5):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Runtime event signature expired")
    payload = b".".join([workspace_id.encode(), timestamp.encode(), body])
    expected = hmac.new(
        settings.effective_ingest_signing_secret.encode(),
        payload,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid runtime event signature")


async def ingest_gateway_runtime_events(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    source_service: str,
    events: list[dict[str, Any]],
) -> int:
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found")

    accepted = 0
    now = datetime.now(UTC)
    for event in events:
        event_type = str(event.get("event_type") or "").strip()
        if event_type not in VALID_GATEWAY_RUNTIME_EVENT_TYPES:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Unsupported runtime event type '{event_type}'",
            )
        if str(event.get("workspace_id")) != str(workspace_id):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Runtime event workspace_id must match the batch workspace_id",
            )

        if event_type in {"gateway.request.completed", "gateway.request.rejected"}:
            request_id = event.get("request_id")
            if request_id is None:
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "request_id is required for gateway request events"
                )
            existing = await db.get(GatewayRequest, request_id)
            if existing is None:
                created_at = event.get("completed_at") or event.get("started_at") or now
                if isinstance(created_at, str):
                    created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                route_id = event.get("route_id")
                request_row = GatewayRequest(
                    id=request_id
                    if isinstance(request_id, uuid.UUID)
                    else uuid.UUID(str(request_id)),
                    workspace_id=workspace_id,
                    route_id=uuid.UUID(str(route_id)) if route_id else None,
                    model_requested=str(event.get("model_requested") or "unknown"),
                    model_used=(
                        str(event["model_used"]) if event.get("model_used") is not None else None
                    ),
                    cache_hit=bool(event.get("cache_hit") or False),
                    input_tokens=event.get("input_tokens"),
                    output_tokens=event.get("output_tokens"),
                    latency_ms=event.get("latency_ms"),
                    status=str(
                        event.get("status")
                        or ("error" if event_type == "gateway.request.rejected" else "success")
                    ),
                    decision_reason=(
                        str(event["decision_reason"])
                        if event.get("decision_reason") is not None
                        else None
                    ),
                    config_fingerprint={
                        "provider": event.get("provider"),
                        "cost_usd": str(event["cost_usd"])
                        if event.get("cost_usd") is not None
                        else None,
                        "semantic_cache_hit": bool(event.get("semantic_cache_hit") or False),
                        "stream": bool(event.get("stream") or False),
                        "source_service": source_service,
                    },
                    segment_key=source_service,
                    created_at=created_at,
                )
                db.add(request_row)
                from runledger_api.services.gateway_controls import (  # noqa: PLC0415
                    queue_route_usage,
                )

                queue_route_usage(
                    db,
                    workspace_id,
                    request_row.route_id,
                    request_row.input_tokens,
                    request_row.output_tokens,
                    status=request_row.status,
                    when=created_at if isinstance(created_at, datetime) else None,
                )
            await kafka_export.publish_event(
                db,
                workspace_id=workspace_id,
                event_type=event_type,
                payload={
                    **event,
                    "source": source_service,
                    "run_id": str(request_id),
                    "gateway_request_id": str(request_id),
                    "event_summary": f"Gateway runtime event: {event_type}",
                    "idempotency_key": f"runtime-event:{event_type}:{request_id}",
                },
            )
            accepted += 1
            continue

        if event_type == "gateway.enforcement.applied":
            await kafka_export.publish_event(
                db,
                workspace_id=workspace_id,
                event_type=event_type,
                payload={
                    **event,
                    "source": source_service,
                    "event_summary": "Gateway enforcement applied",
                    "idempotency_key": (
                        f"runtime-event:{event_type}:{event.get('request_id') or accepted}:{event.get('action') or 'unknown'}"
                    ),
                },
            )
            accepted += 1
            continue

        if event_type == "gateway.route.health":
            route_id = event.get("route_id")
            route = await db.get(GatewayRoute, route_id) if route_id else None
            if route is None or route.workspace_id != workspace_id:
                raise HTTPException(
                    status.HTTP_404_NOT_FOUND, "Gateway route not found for health event"
                )
            route.last_health_check_at = now
            if event.get("consecutive_failures") is not None:
                route.consecutive_health_failures = int(event["consecutive_failures"])
            deployment_status = str(event.get("deployment_status") or "").strip().lower()
            if deployment_status == "healthy":
                route.disabled_reason = None
            elif deployment_status in {"degraded", "down"}:
                route.disabled_reason = (
                    str(event["health_summary"])
                    if event.get("health_summary") is not None
                    else route.disabled_reason
                )
            await kafka_export.publish_event(
                db,
                workspace_id=workspace_id,
                event_type=event_type,
                payload={
                    **event,
                    "source": source_service,
                    "event_summary": "Gateway route health updated",
                    "idempotency_key": f"runtime-event:{event_type}:{route.id}:{route.last_health_check_at.isoformat()}",
                },
            )
            accepted += 1

    from runledger_api.services.gateway_controls import (  # noqa: PLC0415
        commit_with_route_usage,
    )

    await commit_with_route_usage(db)
    return accepted
