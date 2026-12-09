"""The gateway's async write path (W5-D).

gateway-rs no longer waits for the API after the provider answers. It queues each
``finalize``, ``route_result`` (success) and ``mirror`` write on a Redis stream, in one
Lua script that also adds the call to the Redis counters enforcement reads:

- the route's cost-cap token hashes (``rl:costcap:…``), with an in-flight marker so a
  concurrent seed from Postgres is dropped (the scheme of ``gateway_controls``), and
- the pending-spend hash of every budget the call counts against
  (``rl:budget:<id>:pending:<period>``), which ``budgets.get_budget_spend`` adds to the
  cached period total.

The gateway writer (``workers.gateway_writer``) reads the stream in a consumer group and
records each write durably and idempotently (``gateway_write_events``), then clears the
in-flight markers and pending entries and acknowledges the entry. This module holds the
pieces both sides share: key names, the idempotency claim, the counters an event
carries, the spend plan preflight hands to gateway-rs, stream status for the System
Status page, the dead-letter stream, and reconciliation.

Stream entry fields: ``kind`` (finalize | route_result | mirror | decision), ``event_id``,
``at_ms`` (when the gateway queued it), ``body`` (the JSON the synchronous endpoint
takes), and for finalize ``counters`` (JSON: ``budget_keys``, ``costcap_keys``).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.config import settings
from runledger_api.models.gateway import GatewayWriteEvent

log = structlog.get_logger()

KINDS = ("finalize", "route_result", "mirror")
# provider_call ids derived from an event id, so even the budget_spend_calls claim
# (the second idempotency layer) sees the same id on a redelivery.
_PROVIDER_CALL_NS = uuid.UUID("6f2c4d1e-5b0a-4f3e-9d6c-8a7b2e1f0c3d")
# A pending-spend entry older than this is dropped by reconciliation: its event was
# recorded and the clear was lost, or it sat in the dead-letter stream for a day.
PENDING_MAX_AGE_S = 24 * 3600


def stream_key() -> str:
    return settings.gateway_write_stream


def dead_letter_key() -> str:
    return f"{settings.gateway_write_stream}:dead"


def attempts_key() -> str:
    return f"{settings.gateway_write_stream}:attempts"


# ── Idempotency ───────────────────────────────────────────────────────────────


def provider_call_id_for(event_id: uuid.UUID | None) -> uuid.UUID | None:
    """The provider_call id of an event's call (None: a fresh one is minted)."""
    return uuid.uuid5(_PROVIDER_CALL_NS, str(event_id)) if event_id is not None else None


async def event_recorded(db: AsyncSession, event_id: uuid.UUID) -> bool:
    return (
        await db.execute(
            select(GatewayWriteEvent.event_id).where(GatewayWriteEvent.event_id == event_id)
        )
    ).scalar_one_or_none() is not None


async def claim_event(
    db: AsyncSession,
    event_id: uuid.UUID,
    *,
    kind: str,
    source: str,
    workspace_id: uuid.UUID | None,
    request_id: uuid.UUID | None,
) -> bool:
    """Insert the event's idempotency key in the caller's transaction.

    False when the event is already recorded (or another writer holds it right now:
    the unique key makes the second insert wait for the first transaction, then skip)."""
    stmt = (
        pg_insert(GatewayWriteEvent)
        .values(
            event_id=event_id,
            kind=kind,
            source=(source or "sync")[:16],
            workspace_id=workspace_id,
            request_id=request_id,
        )
        .on_conflict_do_nothing(index_elements=["event_id"])
        .returning(GatewayWriteEvent.event_id)
    )
    return (await db.execute(stmt)).scalar_one_or_none() is not None


# ── Counters gateway-rs applied on the request path ───────────────────────────


@dataclass
class AppliedCounters:
    """The Redis counters gateway-rs updated when it queued an event."""

    event_id: str
    at_ms: int | None = None
    budget_keys: list[str] = field(default_factory=list)
    costcap_keys: list[str] = field(default_factory=list)

    @classmethod
    def from_entry(cls, event_id: str, at_ms: int | None, raw: str | None) -> AppliedCounters:
        data: dict[str, Any] = {}
        if raw:
            try:
                loaded = json.loads(raw)
                data = loaded if isinstance(loaded, dict) else {}
            except ValueError:
                data = {}
        return cls(
            event_id=event_id,
            at_ms=at_ms,
            budget_keys=[str(k) for k in data.get("budget_keys") or [] if _is_budget_key(k)],
            costcap_keys=[str(k) for k in data.get("costcap_keys") or [] if _is_costcap_key(k)],
        )


def _is_budget_key(key: Any) -> bool:
    return isinstance(key, str) and key.startswith("rl:budget:") and ":pending:" in key


def _is_costcap_key(key: Any) -> bool:
    return isinstance(key, str) and key.startswith("rl:costcap:")


def event_time(counters: AppliedCounters | None) -> datetime | None:
    """When the gateway queued the event: its spend lands in that budget period."""
    if counters is None or counters.at_ms is None:
        return None
    return datetime.fromtimestamp(counters.at_ms / 1000, tz=UTC)


async def clear_applied_counters(redis: Any, counters: AppliedCounters) -> None:
    """Once the durable write committed: drop the event's pending-spend entries (the
    cached total now includes it) and its cost-cap in-flight markers (the increment
    stays; the Postgres sum now counts the row too). Idempotent; errors are logged and
    left to reconciliation."""
    if not counters.budget_keys and not counters.costcap_keys:
        return
    try:
        pipe = redis.pipeline(transaction=False)
        for key in counters.budget_keys:
            pipe.hdel(key, counters.event_id)
        for key in counters.costcap_keys:
            pipe.zrem(f"{key}:p", counters.event_id)
        await pipe.execute()
    except Exception:  # noqa: BLE001
        log.warning("gateway_write_counters_clear_failed", event_id=counters.event_id)


# ── Spend plan (preflight → gateway-rs) ───────────────────────────────────────


async def build_spend_plan(
    db: AsyncSession,
    redis: Any,
    *,
    workspace_id: uuid.UUID,
    api_key_id: uuid.UUID | None,
    end_user_id: str | None,
    feature_tag: str | None,
    principal_user_id: uuid.UUID | None,
    steps: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Per execution step: the route's price and the pending-spend keys of the budgets a
    call it serves counts against (the same match ``record_budget_spend`` makes).

    None when the workspace has no budgets: gateway-rs then adds nothing, and nothing
    is priced here. Prices are read like ``calculate_cost`` reads them; a route without
    a price gets no pending spend (its durable record has no cost either)."""
    from runledger_api.services.budgets import (  # noqa: PLC0415
        _match_scope,
        _period_key,
        build_budget_scope,
        get_workspace_budgets_cached,
    )
    from runledger_api.services.gateway_hotpath import is_missing, ttl_cache  # noqa: PLC0415
    from runledger_api.services.pricing import get_effective_pricing  # noqa: PLC0415

    budgets = await get_workspace_budgets_cached(redis, db, workspace_id)
    if not budgets:
        return None
    now = datetime.now(UTC)
    plan: dict[str, Any] = {}
    for step in steps:
        route_id = str(step["route_id"])
        provider, model = str(step["provider"]), str(step["target_model"])
        if route_id in plan:
            continue
        scope = await build_budget_scope(
            db,
            budgets,
            workspace_id=workspace_id,
            api_key_id=api_key_id,
            end_user_id=end_user_id,
            feature_tag=feature_tag,
            provider=provider,
            model=model,
            principal_user_id=principal_user_id,
        )
        matched = _match_scope(budgets, scope)
        if not matched:
            continue
        price_key = ("spend_plan_price", str(workspace_id), provider, model)
        price = ttl_cache.get(price_key)
        if is_missing(price):
            row = await get_effective_pricing(
                db, provider=provider, model=model, workspace_id=workspace_id
            )
            price = (
                (str(row.input_cost_per_1m), str(row.output_cost_per_1m))
                if row is not None
                else None
            )
            ttl_cache.put(price_key, price)
        if price is None:
            continue
        plan[route_id] = {
            "input_per_1m": price[0],
            "output_per_1m": price[1],
            "budget_keys": [
                _pending_key(b["id"], _period_key(b["period_type"], now)) for b in matched
            ],
        }
    return {"steps": plan} if plan else None


def _pending_key(budget_id: str, period_key: str) -> str:
    from runledger_api.services.budgets import pending_spend_key  # noqa: PLC0415

    return pending_spend_key(budget_id, period_key)


# ── Stream status (System Status page) ────────────────────────────────────────


async def stream_status(db: AsyncSession | None, redis: Any) -> dict[str, Any]:
    """Length, consumer-group lag and pending count, oldest pending age, dead letters,
    consumers, and the writes that reached the API synchronously in the last hour
    (sync fallbacks mean gateway-rs could not use the stream)."""
    out: dict[str, Any] = {
        "stream": stream_key(),
        "status": "unknown",
        "length": None,
        "lag": None,
        "pending": None,
        "oldest_pending_age_seconds": None,
        "dead_letters": None,
        "consumers": [],
        "sync_fallbacks_1h": None,
        "stream_writes_1h": None,
    }
    try:
        out["length"] = int(await redis.xlen(stream_key()))
        out["dead_letters"] = int(await redis.xlen(dead_letter_key()))
        groups = await redis.xinfo_groups(stream_key())
        group = next(
            (g for g in groups if _text(g.get("name")) == settings.gateway_write_group), None
        )
        if group is not None:
            out["pending"] = int(group.get("pending") or 0)
            lag = group.get("lag")
            out["lag"] = int(lag) if lag is not None else None
            consumers = await redis.xinfo_consumers(stream_key(), settings.gateway_write_group)
            out["consumers"] = [
                {
                    "name": _text(c.get("name")),
                    "pending": int(c.get("pending") or 0),
                    "idle_seconds": round(int(c.get("idle") or 0) / 1000, 1),
                }
                for c in consumers
            ]
            if out["pending"]:
                first = await redis.xpending_range(
                    stream_key(), settings.gateway_write_group, min="-", max="+", count=1
                )
                if first:
                    out["oldest_pending_age_seconds"] = round(
                        int(first[0].get("time_since_delivered") or 0) / 1000, 1
                    )
        out["status"] = _status(out, group is not None)
    except Exception as exc:  # noqa: BLE001
        # No stream yet (nothing queued) reads as an empty, idle stream.
        if "no such key" in str(exc).lower():
            out.update({"length": 0, "status": "idle"})
        else:
            log.warning("gateway_write_stream_status_failed", error=str(exc)[:200])
            out["status"] = "unknown"
    if db is not None:
        try:
            since = datetime.now(UTC) - timedelta(hours=1)
            rows = (
                await db.execute(
                    select(GatewayWriteEvent.source, func.count())
                    .where(GatewayWriteEvent.created_at >= since)
                    .group_by(GatewayWriteEvent.source)
                )
            ).all()
            counts = {str(source): int(n) for source, n in rows}
            out["sync_fallbacks_1h"] = counts.get("sync_fallback", 0)
            out["stream_writes_1h"] = counts.get("stream", 0)
        except Exception as exc:  # noqa: BLE001
            log.warning("gateway_write_event_counts_failed", error=str(exc)[:200])
    return out


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _status(info: dict[str, Any], has_group: bool) -> str:
    if not has_group:
        return "idle" if not info.get("length") else "stale"
    if info.get("dead_letters"):
        return "degraded"
    if not info.get("consumers"):
        return "stale" if info.get("lag") or info.get("pending") else "idle"
    age = info.get("oldest_pending_age_seconds") or 0
    if age > settings.gateway_write_claim_idle_ms / 1000 * 2 or (info.get("lag") or 0) > 10_000:
        return "behind"
    return "ok"


# ── Dead letters ──────────────────────────────────────────────────────────────


async def dead_letter(
    redis: Any, entry_id: str, fields: dict[str, Any], *, attempts: int, error: str
) -> None:
    """Move an entry that kept failing to the dead-letter stream and acknowledge it.

    Its pending spend stays in the budget counters (the provider was paid) until it is
    replayed and recorded, or reconciliation drops it after PENDING_MAX_AGE_S."""
    pipe = redis.pipeline(transaction=True)
    pipe.xadd(
        dead_letter_key(),
        {
            **{k: v for k, v in fields.items() if k not in {"error", "attempts", "source_id"}},
            "source_id": entry_id,
            "attempts": str(attempts),
            "error": error[:2000],
            "failed_at_ms": str(int(time.time() * 1000)),
        },
    )
    pipe.xack(stream_key(), settings.gateway_write_group, entry_id)
    pipe.hdel(attempts_key(), entry_id)
    await pipe.execute()
    log.error(
        "gateway_write_dead_lettered",
        entry_id=entry_id,
        kind=fields.get("kind"),
        event_id=fields.get("event_id"),
        attempts=attempts,
        error=error[:300],
    )


async def list_dead_letters(redis: Any, *, limit: int = 50) -> list[dict[str, Any]]:
    entries = await redis.xrevrange(dead_letter_key(), max="+", min="-", count=limit)
    out = []
    for entry_id, fields in entries:
        f = {_text(k): _text(v) for k, v in fields.items()}
        body: dict[str, Any] = {}
        try:
            body = json.loads(f.get("body") or "{}")
        except ValueError:
            body = {}
        out.append(
            {
                "id": _text(entry_id),
                "kind": f.get("kind"),
                "event_id": f.get("event_id"),
                "workspace_id": body.get("workspace_id"),
                "request_id": body.get("request_id"),
                "attempts": int(f.get("attempts") or 0),
                "error": f.get("error"),
                "queued_at": _ms_iso(f.get("at_ms")),
                "failed_at": _ms_iso(f.get("failed_at_ms")),
            }
        )
    return out


def _ms_iso(value: str | None) -> str | None:
    try:
        return datetime.fromtimestamp(int(value or "") / 1000, tz=UTC).isoformat()
    except ValueError:
        return None


async def replay_dead_letter(redis: Any, entry_id: str) -> bool:
    """Queue a dead letter on the write stream again (same event id, so a write that
    did land after all is still recorded once). False when the entry is unknown."""
    found = await redis.xrange(dead_letter_key(), min=entry_id, max=entry_id, count=1)
    if not found:
        return False
    _, fields = found[0]
    f = {_text(k): _text(v) for k, v in fields.items()}
    replay = {k: v for k, v in f.items() if k in {"kind", "event_id", "at_ms", "body", "counters"}}
    pipe = redis.pipeline(transaction=True)
    pipe.xadd(stream_key(), replay)
    pipe.xdel(dead_letter_key(), entry_id)
    await pipe.execute()
    log.info("gateway_write_dead_letter_replayed", entry_id=entry_id, event_id=f.get("event_id"))
    return True


async def discard_dead_letter(redis: Any, entry_id: str) -> bool:
    """Drop a dead letter for good (an operator decided it must not be recorded), and
    remove its pending spend from the budget counters."""
    found = await redis.xrange(dead_letter_key(), min=entry_id, max=entry_id, count=1)
    if not found:
        return False
    _, fields = found[0]
    f = {_text(k): _text(v) for k, v in fields.items()}
    counters = AppliedCounters.from_entry(f.get("event_id") or "", None, f.get("counters"))
    await clear_applied_counters(redis, counters)
    await redis.xdel(dead_letter_key(), entry_id)
    log.warning(
        "gateway_write_dead_letter_discarded", entry_id=entry_id, event_id=counters.event_id
    )
    return True


# ── Reconciliation ────────────────────────────────────────────────────────────


async def reconcile(db: AsyncSession, redis: Any) -> dict[str, int]:
    """Bring the Redis counters back in line with Postgres (beat, every 5 minutes).

    - A pending-spend entry whose event is recorded is removed (the writer committed
      but crashed before clearing it); one older than PENDING_MAX_AGE_S is removed too
      (logged: its write never landed). Every other entry is still queued, pending or
      dead-lettered, so it stays counted.
    - Cost-cap in-flight markers need nothing: seeds ignore markers older than a
      minute, and seeds expire after an hour.
    - The cached budget totals (``rl:budget:*:spend:*``) are a five-minute cache of
      ``budget_spend``, and ``budgets.budget_spend_sync`` (nightly) recomputes
      ``budget_spend`` from provider_calls, so drift there heals on its own.
    - Recorded event ids older than the retention are deleted.
    """
    removed = expired = 0
    now_ms = int(time.time() * 1000)
    async for key in redis.scan_iter(match="rl:budget:*:pending:*", count=500):
        entries = await redis.hgetall(key)
        if not entries:
            continue
        ids: dict[uuid.UUID, str] = {}
        for event_id, value in entries.items():
            event = _text(event_id)
            try:
                ids[uuid.UUID(event)] = _text(value)
            except ValueError:
                await redis.hdel(key, event)
                removed += 1
        if not ids:
            continue
        recorded = set(
            (
                await db.execute(
                    select(GatewayWriteEvent.event_id).where(
                        GatewayWriteEvent.event_id.in_(list(ids))
                    )
                )
            )
            .scalars()
            .all()
        )
        for event_uuid, value in ids.items():
            at_ms = _pending_at_ms(value)
            if event_uuid in recorded:
                await redis.hdel(key, str(event_uuid))
                removed += 1
            elif at_ms is not None and now_ms - at_ms > PENDING_MAX_AGE_S * 1000:
                await redis.hdel(key, str(event_uuid))
                expired += 1
                log.warning(
                    "gateway_write_pending_spend_expired", key=_text(key), event_id=str(event_uuid)
                )
    cutoff = datetime.now(UTC) - timedelta(days=settings.gateway_write_event_retention_days)
    pruned = (
        await db.execute(delete(GatewayWriteEvent).where(GatewayWriteEvent.created_at < cutoff))
    ).rowcount or 0
    await db.commit()
    return {"pending_removed": removed, "pending_expired": expired, "events_pruned": int(pruned)}


def _pending_at_ms(value: str) -> int | None:
    try:
        return int(value.split(":", 1)[1])
    except (IndexError, ValueError):
        return None
