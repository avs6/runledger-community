"""The gateway decision engine switch and its statistics (W5-B).

gateway-rs decides the preflight itself from the rule snapshot when a workspace runs
the Rust engine (docs/gateway/decision-engine.mdx). Each workspace has one setting,
``workspaces.gateway_decision_engine``:

* ``python`` — the Python preflight decides every request (the default).
* ``shadow`` — the Python preflight decides and is served; gateway-rs also decides,
  without changing anything, and counts whether the two answers match.
* ``rust``   — gateway-rs decides and is served; whatever it can't decide falls back to
  the Python preflight.

Switching to ``rust`` needs shadow evidence: at least one compared request and no
mismatch over the last :data:`EVIDENCE_DAYS` days (``force`` overrides it). Rolling
back is the same switch, with no redeploy: the change is published in the workspace's
snapshot, which gateway-rs re-reads on the invalidation message.

gateway-rs writes the statistics to Redis (``apps/gateway-rs/src/engine/store.rs``);
this module reads them. It also records what the Python preflight would have written
for a request Rust decided (pre-call guardrail events, the key's ``last_used_at``).
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.guardrails import GuardrailEvent
from runledger_api.models.tenant import ApiKey, Workspace

ENGINES = ("python", "shadow", "rust")
EVIDENCE_DAYS = 7
STATS_PREFIX = "runledger:gw:engine:stats:"
LATENCY_PREFIX = "runledger:gw:engine:latency:"
MISMATCH_PREFIX = "runledger:gw:engine:mismatches:"
# The plan's target: decision overhead at most 2 ms p99.
OVERHEAD_TARGET_MS = 2.0


def _days(now: datetime, days: int) -> list[str]:
    return [(now - timedelta(days=i)).strftime("%Y%m%d") for i in range(days)]


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[index]


def _counts(raw: dict[Any, Any] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for key, value in (raw or {}).items():
        name = key.decode() if isinstance(key, bytes) else str(key)
        try:
            out[name] = int(value)
        except (TypeError, ValueError):
            continue
    return out


def _summary(counts: dict[str, int], latencies_us: list[float]) -> dict[str, Any]:
    compared = counts.get("shadow_compared", 0)
    mismatches = counts.get("shadow_mismatch", 0)
    served = counts.get("rust_served", 0)
    fallbacks = counts.get("fallback", 0)
    decided = compared + served
    reasons = {
        key.removeprefix("fallback:"): value
        for key, value in sorted(counts.items())
        if key.startswith("fallback:")
    }
    p50 = _percentile(latencies_us, 50)
    p99 = _percentile(latencies_us, 99)
    return {
        "shadow_compared": compared,
        "shadow_mismatches": mismatches,
        "shadow_mismatch_rate": round(mismatches / compared, 6) if compared else None,
        "rust_served": served,
        "fallbacks": fallbacks,
        "fallback_rate": round(fallbacks / (decided + fallbacks), 6)
        if decided + fallbacks
        else None,
        "fallback_reasons": reasons,
        "overhead_p50_ms": round(p50 / 1000, 3) if p50 is not None else None,
        "overhead_p99_ms": round(p99 / 1000, 3) if p99 is not None else None,
        "overhead_samples": len(latencies_us),
    }


async def _window_counts(redis: Any, workspace_id: str, days: int) -> dict[str, int]:
    pipe = redis.pipeline()
    for day in _days(datetime.now(UTC), days):
        pipe.hgetall(f"{STATS_PREFIX}{workspace_id}:{day}")
    totals: dict[str, int] = {}
    for raw in await pipe.execute():
        for key, value in _counts(raw).items():
            totals[key] = totals.get(key, 0) + value
    return totals


async def _latencies(redis: Any, workspace_id: str) -> list[float]:
    raw = await redis.lrange(f"{LATENCY_PREFIX}{workspace_id}", 0, -1)
    out: list[float] = []
    for value in raw or []:
        try:
            out.append(float(value))
        except (TypeError, ValueError):
            continue
    return out


async def engine_stats(redis: Any, workspace_id: uuid.UUID | str) -> dict[str, Any]:
    """One workspace: the last :data:`EVIDENCE_DAYS` days and the counters since start."""
    ws = str(workspace_id)
    latencies = await _latencies(redis, ws)
    window = _summary(await _window_counts(redis, ws, EVIDENCE_DAYS), latencies)
    total = _summary(_counts(await redis.hgetall(f"{STATS_PREFIX}{ws}")), latencies)
    mismatches: list[dict[str, Any]] = []
    for raw in await redis.lrange(f"{MISMATCH_PREFIX}{ws}", 0, 19) or []:
        try:
            mismatches.append(json.loads(raw))
        except (TypeError, ValueError):
            continue
    return {
        "window_days": EVIDENCE_DAYS,
        "window": window,
        "total": total,
        "recent_mismatches": mismatches,
        "ready_for_rust": window["shadow_compared"] > 0 and window["shadow_mismatches"] == 0,
        "overhead_target_ms": OVERHEAD_TARGET_MS,
    }


def switch_problem(target: str, stats: dict[str, Any]) -> str | None:
    """Why a switch to ``target`` needs ``force``, or None."""
    if target != "rust" or stats["ready_for_rust"]:
        return None
    window = stats["window"]
    if window["shadow_compared"] == 0:
        return (
            f"No shadow comparisons in the last {EVIDENCE_DAYS} days: run the workspace in "
            "shadow first (or pass force=true)."
        )
    return (
        f"{window['shadow_mismatches']} shadow mismatch(es) in the last {EVIDENCE_DAYS} days: "
        "the engines must agree before the switch (or pass force=true)."
    )


async def platform_summary(db: AsyncSession, redis: Any) -> dict[str, Any]:
    """Every workspace, for System Status: engines in use, mismatch and fallback rates
    and decision overhead (the rollout's go / no-go numbers)."""
    rows = (await db.execute(select(Workspace.id, Workspace.gateway_decision_engine))).all()
    by_engine = {engine: 0 for engine in ENGINES}
    totals: dict[str, int] = {}
    latencies: list[float] = []
    mismatching: list[str] = []
    for workspace_id, engine in rows[:2000]:
        by_engine[engine if engine in by_engine else "python"] += 1
        counts = await _window_counts(redis, str(workspace_id), EVIDENCE_DAYS)
        if not counts:
            continue
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
        if counts.get("shadow_mismatch"):
            mismatching.append(str(workspace_id))
        latencies.extend(await _latencies(redis, str(workspace_id)))
    window = _summary(totals, latencies)
    if not totals:
        state = "idle"
    elif window["shadow_mismatches"] or (
        window["overhead_p99_ms"] is not None and window["overhead_p99_ms"] > OVERHEAD_TARGET_MS
    ):
        state = "degraded"
    else:
        state = "ok"
    return {
        "status": state,
        "workspaces_by_engine": by_engine,
        "window_days": EVIDENCE_DAYS,
        "window": window,
        "mismatching_workspaces": mismatching[:20],
        "overhead_target_ms": OVERHEAD_TARGET_MS,
    }


_LAST_USED_INTERVAL = timedelta(minutes=5)


async def record_decision(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    event_id: uuid.UUID | None = None,
    source: str = "sync",
) -> int | None:
    """A decision record sent on its own (a refused request, or one that ended without
    a finalize; an allowed request carries it on its finalize instead): gateway-rs
    queues it on the write stream (kind ``decision``) and the gateway writer records it
    here, or posts it to ``/gateway/runtime/internal/decision-record`` without a stream.
    ``event_id`` makes a redelivered entry a no-op (returns None). Commits."""
    from runledger_api.services import gateway_writes  # noqa: PLC0415

    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    request_ids = {
        str(e["gateway_request_id"])
        for e in payload.get("guardrail_events") or []
        if e.get("gateway_request_id")
    }
    if event_id is not None and not await gateway_writes.claim_event(
        db,
        event_id,
        kind="decision",
        source=source,
        workspace_id=workspace_id,
        request_id=uuid.UUID(next(iter(request_ids))) if len(request_ids) == 1 else None,
    ):
        await db.rollback()
        return None
    written = await insert_decision_record(db, payload)
    await db.commit()
    return written


async def _record_rust_cache(
    db: AsyncSession, workspace_id: uuid.UUID, api_key_id: uuid.UUID | None, cache: dict[str, Any]
) -> None:
    """The exact-cache bookkeeping of a request gateway-rs decided (Wave 5.5): a miss
    counts against the profile; a hit served from the Redis mirror bumps the entry's hit
    count, counts the hit with its savings and records the request, as the Python
    preflight does on a hit (``routers/gateway_runtime._preflight``)."""
    from runledger_api.models.gateway import PromptCache  # noqa: PLC0415
    from runledger_api.services.gateway import record_gateway_request  # noqa: PLC0415
    from runledger_api.services.gateway_cache import record_cache_outcome  # noqa: PLC0415

    if cache.get("exact") == "miss":
        await record_cache_outcome(db, workspace_id, hit=False, commit=False)
        return
    hit = cache.get("hit")
    if cache.get("exact") != "hit" or not isinstance(hit, dict):
        return
    entry_id = hit.get("entry_id")
    if entry_id:
        await db.execute(
            update(PromptCache)
            .where(PromptCache.id == uuid.UUID(str(entry_id)))
            .values(hit_count=PromptCache.hit_count + 1)
        )
    savings = None
    if hit.get("provider") and hit.get("target_model"):
        from runledger_api.services.pricing import calculate_cost  # noqa: PLC0415

        try:
            savings = await calculate_cost(
                db,
                provider=hit["provider"],
                model=hit["target_model"],
                input_tokens=hit.get("prompt_tokens"),
                output_tokens=hit.get("completion_tokens"),
                workspace_id=workspace_id,
            )
        except Exception:  # noqa: BLE001
            savings = None
    await record_cache_outcome(db, workspace_id, hit=True, commit=False, savings_usd=savings)
    request_id = hit.get("request_id")
    await record_gateway_request(
        db=db,
        workspace_id=workspace_id,
        model_requested=hit.get("model_requested") or "",
        route=None,
        model_used=hit.get("model"),
        cache_hit=True,
        input_tokens=hit.get("prompt_tokens"),
        output_tokens=hit.get("completion_tokens"),
        latency_ms=0,
        req_status="cache_hit",
        decision_reason="cache_hit",
        config_fingerprint={"decision": hit.get("decision") or {}},
        request_id=uuid.UUID(str(request_id)) if request_id else None,
        api_key_id=api_key_id,
        workflow=hit.get("workflow"),
        commit=False,
        count_route_usage=False,
    )


async def insert_decision_record(
    db: AsyncSession, payload: dict[str, Any], *, run_id: uuid.UUID | None = None
) -> int:
    """What the Python preflight writes while deciding, for a request Rust decided: the
    pre-call guardrail events (one per evaluated rule) and the key's usage stamp, in the
    caller's transaction. Events whose request already has its run are linked to it
    (the stream gives no order between a lone decision entry and the finalize, which
    links the rest). A finalize passes the ``run_id`` it just recorded. Returns the number of
    events written."""
    from runledger_api.models.gateway import GatewayRequest  # noqa: PLC0415

    workspace_id = uuid.UUID(str(payload["workspace_id"]))
    api_key_id = payload.get("api_key_id")
    key_uuid = uuid.UUID(str(api_key_id)) if api_key_id else None
    events = payload.get("guardrail_events") or []
    request_ids = {
        uuid.UUID(str(e["gateway_request_id"])) for e in events if e.get("gateway_request_id")
    }
    runs: dict[uuid.UUID, uuid.UUID] = {}
    if request_ids and run_id is None:
        found = await db.execute(
            select(GatewayRequest.id, GatewayRequest.run_id).where(
                GatewayRequest.workspace_id == workspace_id,
                GatewayRequest.id.in_(request_ids),
                GatewayRequest.run_id.is_not(None),
            )
        )
        runs = {rid: run for rid, run in found.all() if run is not None}
    rows = []
    for event in events:
        rule_id = event.get("guardrail_rule_id")
        if not rule_id:
            continue
        request_id = event.get("gateway_request_id")
        user_id = event.get("user_id")
        end_user_id = event.get("end_user_id")
        rows.append(
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "guardrail_rule_id": uuid.UUID(str(rule_id)),
                # NOT NULL: a malformed event must not fail the run it rides with.
                "guardrail_name": event.get("guardrail_name") or "unnamed",
                "mode": event.get("mode") or "pre_call",
                "decision": event.get("decision") or "allow",
                "reason": event.get("reason"),
                "latency_ms": 0.0,
                "request_metadata": {
                    "model": event.get("model"),
                    "user_id": user_id,
                    "end_user_id": end_user_id,
                },
                "gateway_request_id": uuid.UUID(str(request_id)) if request_id else None,
                "run_id": run_id or (runs.get(uuid.UUID(str(request_id))) if request_id else None),
                "api_key_id": key_uuid,
                "workflow": event.get("workflow"),
                "model": event.get("model"),
                "user_id": user_id or end_user_id,
                "error": None,
            }
        )
    if rows:
        await db.execute(insert(GuardrailEvent), rows)
    cache = payload.get("cache")
    if isinstance(cache, dict):
        await _record_rust_cache(db, workspace_id, key_uuid, cache)
    if key_uuid is not None and payload.get("stamp_last_used"):
        now = datetime.now(UTC)
        await db.execute(
            update(ApiKey)
            .where(
                ApiKey.id == key_uuid,
                ApiKey.workspace_id == workspace_id,
                (ApiKey.last_used_at.is_(None)) | (ApiKey.last_used_at < now - _LAST_USED_INTERVAL),
            )
            .values(last_used_at=now)
        )
    return len(rows)
