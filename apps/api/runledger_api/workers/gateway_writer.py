"""Gateway writer: drains the gateway's write stream into Postgres (W5-D).

gateway-rs queues ``finalize``, ``route_result``, ``mirror`` and ``decision`` (W5-B: the
pre-call guardrail events of a request its decision engine decided) writes on a Redis stream
(``GATEWAY_WRITE_STREAM``) instead of waiting for the API. This process reads them in a
consumer group and records each one with the same writer the synchronous endpoints use,
idempotently (``gateway_write_events``):

- read: ``XREADGROUP`` (``GATEWAY_WRITE_BATCH`` entries, block 1 s);
- ack: ``XACK`` only after the durable write committed;
- crash recovery: an entry delivered but not acknowledged for
  ``GATEWAY_WRITE_CLAIM_IDLE_MS`` (its writer died mid-batch, or the write failed) is
  claimed with ``XAUTOCLAIM`` and retried, by this or another writer;
- dead letter: after ``GATEWAY_WRITE_MAX_ATTEMPTS`` failed attempts (or a permanent
  error such as a deleted route) the entry moves to ``<stream>:dead`` for an operator to
  replay or discard (System Status page);
- trim: acknowledged entries are trimmed (``XTRIM MINID``); nothing unacknowledged is
  ever trimmed. gateway-rs bounds the stream by refusing to queue past
  ``RUNLEDGER_GATEWAY_WRITE_STREAM_MAX_LEN`` and writing synchronously instead.

Run it as its own process (compose: ``runledger-gateway-writer``)::

    python -m runledger_api.workers.gateway_writer

Several writers can run side by side (each is one consumer of the group). The Celery
task ``gateway_writes.reconcile`` (beat, every 5 minutes) reconciles the Redis counters
with Postgres; see ``services.gateway_writes.reconcile``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import socket
import time
import uuid

import structlog
from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from runledger_api.core.celery_app import celery_app
from runledger_api.core.config import settings
from runledger_api.services import gateway_writes

log = structlog.get_logger()

# How often acknowledged entries are trimmed and dead consumers removed.
_MAINTENANCE_EVERY_S = 10.0
# A consumer with nothing pending and idle this long (a writer that exited) is removed.
_DEAD_CONSUMER_IDLE_MS = 24 * 3600 * 1000


class PermanentWriteError(Exception):
    """A write that can never succeed (unknown workspace or route, malformed entry)."""


def consumer_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


async def ensure_group(redis: Redis) -> None:
    """Create the consumer group (from the start of the stream, so entries queued before
    the first writer ever ran are recorded too)."""
    try:
        await redis.xgroup_create(
            gateway_writes.stream_key(), settings.gateway_write_group, id="0", mkstream=True
        )
    except Exception as exc:  # noqa: BLE001
        if "BUSYGROUP" not in str(exc):
            raise


async def handle_entry(
    factory: async_sessionmaker[AsyncSession], redis: Redis, fields: dict[str, str]
) -> str:
    """Record one stream entry durably; returns what happened (for logs and tests).

    Raises PermanentWriteError for an entry that can never be recorded; any other
    exception is transient and the entry is retried."""
    from runledger_api.routers.gateway_runtime import (  # noqa: PLC0415
        apply_finalize,
        apply_mirror,
        apply_route_result,
    )
    from runledger_api.schemas.gateway import (  # noqa: PLC0415
        GatewayRuntimeFinalizeRequest,
        GatewayRuntimeMirrorRequest,
        GatewayRuntimeRouteResultRequest,
    )

    kind = fields.get("kind")
    event_id = fields.get("event_id") or ""
    try:
        body = json.loads(fields.get("body") or "")
        at_ms = int(fields["at_ms"]) if fields.get("at_ms") else None
        uuid.UUID(event_id)
    except (ValueError, TypeError) as exc:
        raise PermanentWriteError(f"malformed entry: {exc}") from exc
    if not isinstance(body, dict):
        raise PermanentWriteError("malformed entry: body is not an object")

    try:
        async with factory() as db:
            if kind == "finalize":
                finalize = GatewayRuntimeFinalizeRequest.model_validate(
                    {**body, "event_id": event_id, "write_source": "stream"}
                )
                counters = gateway_writes.AppliedCounters.from_entry(
                    event_id, at_ms, fields.get("counters")
                )
                outcome = await apply_finalize(
                    db, finalize, redis=redis, counters=counters, strict_spend=True
                )
                if outcome.duplicate:
                    return "duplicate"
                if outcome.blocked_reason or outcome.held_approval_id:
                    # Only a streamed answer reaches here with a post-call verdict; it
                    # was already delivered, so the verdict is recorded on the run.
                    log.info(
                        "gateway_write_post_call_verdict_after_delivery",
                        event_id=event_id,
                        reason=outcome.blocked_reason,
                    )
                return "recorded"
            if kind == "route_result":
                result = GatewayRuntimeRouteResultRequest.model_validate(
                    {**body, "at_ms": body.get("at_ms") or at_ms}
                )
                if not await apply_route_result(db, result):
                    return "unknown_route"  # deleted since: nothing to record
                return "recorded"
            if kind == "decision":
                from runledger_api.services.gateway_engine import (  # noqa: PLC0415
                    record_decision,
                )

                if not isinstance(body.get("workspace_id"), str):
                    raise PermanentWriteError("decision entry without workspace_id")
                written = await record_decision(
                    db, body, event_id=uuid.UUID(event_id), source="stream"
                )
                return "duplicate" if written is None else "recorded"
            if kind == "mirror":
                mirror = GatewayRuntimeMirrorRequest.model_validate({**body, "event_id": event_id})
                if not await apply_mirror(db, mirror, source="stream", strict_spend=True):
                    return "unknown_route"
                return "recorded"
    except HTTPException as exc:
        if exc.status_code == 404:
            raise PermanentWriteError(str(exc.detail)) from exc
        raise
    except ValueError as exc:  # pydantic ValidationError is a ValueError
        raise PermanentWriteError(f"invalid {kind} body: {exc}"[:500]) from exc
    raise PermanentWriteError(f"unknown kind {kind!r}")


async def process(
    factory: async_sessionmaker[AsyncSession],
    redis: Redis,
    entries: list[tuple[str, dict[str, str]]],
) -> dict[str, int]:
    """Write a batch of entries; ack each one that committed."""
    stats = {"recorded": 0, "duplicate": 0, "failed": 0, "dead_lettered": 0, "other": 0}
    for entry_id, fields in entries:
        if not fields:
            # Trimmed or deleted while pending: nothing left to write.
            await redis.xack(gateway_writes.stream_key(), settings.gateway_write_group, entry_id)
            continue
        try:
            result = await handle_entry(factory, redis, fields)
        except PermanentWriteError as exc:
            attempts = int(await redis.hincrby(gateway_writes.attempts_key(), entry_id, 1))
            await gateway_writes.dead_letter(
                redis, entry_id, fields, attempts=attempts, error=f"permanent: {exc}"
            )
            stats["dead_lettered"] += 1
            continue
        except Exception as exc:  # noqa: BLE001
            attempts = int(await redis.hincrby(gateway_writes.attempts_key(), entry_id, 1))
            if attempts >= settings.gateway_write_max_attempts:
                await gateway_writes.dead_letter(
                    redis, entry_id, fields, attempts=attempts, error=repr(exc)
                )
                stats["dead_lettered"] += 1
            else:
                # Left pending: XAUTOCLAIM retries it once it has been idle long enough.
                log.warning(
                    "gateway_write_failed",
                    entry_id=entry_id,
                    kind=fields.get("kind"),
                    attempts=attempts,
                    error=repr(exc)[:300],
                )
                stats["failed"] += 1
            continue
        pipe = redis.pipeline(transaction=False)
        pipe.xack(gateway_writes.stream_key(), settings.gateway_write_group, entry_id)
        pipe.hdel(gateway_writes.attempts_key(), entry_id)
        await pipe.execute()
        stats[result if result in stats else "other"] += 1
    return stats


async def claim_stale(redis: Redis, consumer: str) -> list[tuple[str, dict[str, str]]]:
    """Entries another (crashed) writer, or a failed attempt, left unacknowledged."""
    claimed: list[tuple[str, dict[str, str]]] = []
    start = "0-0"
    while True:
        reply = await redis.xautoclaim(
            gateway_writes.stream_key(),
            settings.gateway_write_group,
            consumer,
            min_idle_time=settings.gateway_write_claim_idle_ms,
            start_id=start,
            count=settings.gateway_write_batch,
        )
        start, entries = reply[0], reply[1]
        claimed.extend((entry_id, fields or {}) for entry_id, fields in entries)
        if start in ("0-0", b"0-0") or len(claimed) >= settings.gateway_write_batch:
            return claimed


async def read_new(redis: Redis, consumer: str, block_ms: int) -> list[tuple[str, dict[str, str]]]:
    reply = await redis.xreadgroup(
        settings.gateway_write_group,
        consumer,
        {gateway_writes.stream_key(): ">"},
        count=settings.gateway_write_batch,
        block=block_ms,
    )
    out: list[tuple[str, dict[str, str]]] = []
    for _stream, entries in reply or []:
        out.extend((entry_id, fields or {}) for entry_id, fields in entries)
    return out


def _next_id(entry_id: str) -> str:
    ms, _, seq = entry_id.partition("-")
    return f"{ms}-{int(seq or 0) + 1}"


async def maintain(redis: Redis) -> int:
    """Trim what every consumer has acknowledged, and drop consumers that exited.

    MINID is the oldest pending entry, or just past the group's last delivered entry
    when nothing is pending, so an entry not yet acknowledged is never trimmed."""
    stream = gateway_writes.stream_key()
    group = settings.gateway_write_group
    groups = await redis.xinfo_groups(stream)
    info = next((g for g in groups if str(g.get("name")) == group), None)
    if info is None:
        return 0
    summary = await redis.xpending(stream, group)
    if summary and int(summary.get("pending") or 0) > 0:
        min_id = str(summary["min"])
    else:
        last = str(info.get("last-delivered-id") or "0-0")
        if last == "0-0":
            return 0
        min_id = _next_id(last)
    trimmed = int(await redis.xtrim(stream, minid=min_id, approximate=False))
    for consumer in await redis.xinfo_consumers(stream, group):
        if int(consumer.get("pending") or 0) == 0 and int(consumer.get("idle") or 0) > (
            _DEAD_CONSUMER_IDLE_MS
        ):
            await redis.xgroup_delconsumer(stream, group, str(consumer.get("name")))
    return trimmed


async def run(stop: asyncio.Event | None = None, *, block_ms: int = 1000) -> None:
    """The writer loop: claim stale entries, read new ones, write, ack; until ``stop``."""
    stop = stop or asyncio.Event()
    engine = create_async_engine(settings.database_url, pool_size=4, max_overflow=4)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    consumer = consumer_name()
    log.info(
        "gateway_writer_started",
        stream=gateway_writes.stream_key(),
        group=settings.gateway_write_group,
        consumer=consumer,
    )
    last_maintenance = 0.0
    backoff = 0.5
    try:
        while not stop.is_set():
            try:
                await ensure_group(redis)
                entries = await claim_stale(redis, consumer)
                if not entries:
                    entries = await read_new(redis, consumer, block_ms)
                if entries:
                    stats = await process(factory, redis, entries)
                    log.debug("gateway_writer_batch", **stats)
                if time.monotonic() - last_maintenance > _MAINTENANCE_EVERY_S:
                    await maintain(redis)
                    last_maintenance = time.monotonic()
                backoff = 0.5
            except Exception as exc:  # noqa: BLE001
                # Redis or Postgres unreachable: nothing was acknowledged, so nothing is
                # lost; wait and try again.
                log.warning("gateway_writer_loop_error", error=repr(exc)[:300], retry_s=backoff)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=backoff)
                backoff = min(backoff * 2, 10.0)
    finally:
        await redis.aclose()
        await engine.dispose()
        log.info("gateway_writer_stopped", consumer=consumer)


def main() -> None:
    from runledger_api.core.logging import configure_logging  # noqa: PLC0415

    configure_logging()
    stop = asyncio.Event()

    async def _main() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError, RuntimeError):  # Windows
                loop.add_signal_handler(sig, stop.set)
        await run(stop)

    asyncio.run(_main())


# ── Reconciliation (Celery beat) ──────────────────────────────────────────────


@celery_app.task(name="gateway_writes.reconcile")  # type: ignore[untyped-decorator]
def reconcile() -> dict[str, int]:
    """Clear pending budget spend whose write landed, expire day-old entries, prune
    recorded event ids past their retention (services.gateway_writes.reconcile)."""
    return asyncio.run(_reconcile())


async def _reconcile() -> dict[str, int]:
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        async with factory() as db:
            result = await gateway_writes.reconcile(db, redis)
    finally:
        await redis.aclose()
        await engine.dispose()
    log.info("gateway_writes_reconciled", **result)
    return result


if __name__ == "__main__":
    main()
