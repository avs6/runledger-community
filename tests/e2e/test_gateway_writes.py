"""End-to-end verification of the gateway's async write path (W5-D).

gateway-rs queues finalize, route-result and mirror writes on a Redis stream and the
gateway writer records them in Postgres. This module replays that path in process
against a throwaway Postgres and Redis (``inproc``; ``DATABASE_URL`` / ``REDIS_URL``):

  1. Preflight hands gateway-rs a spend plan: the route's price and the pending-spend
     key of every budget the call counts against; ``post_call_checks`` is off without
     response guardrails, so the finalize may be queued.
  2. The gateway's own Lua script (read from ``apps/gateway-rs/src/writes.rs``) queues a
     finalize and, in the same script, adds its cost to the budget's pending spend and
     its tokens to the route's cost-cap counter. Enforcement (``GET /budgets/{id}``,
     ``/budgets/check``) sees the spend before the writer runs.
  3. The writer records the run, request row and spend once; the pending entry is
     cleared, so the budget reads exactly the call's cost (not twice).
  4. Redelivery: an entry written but not acknowledged (writer crashed before XACK)
     is claimed by another writer and recognised as a duplicate: nothing counts twice.
  5. Writer crash mid-batch: a writer reads three entries, records one and dies; a
     second writer claims the other two after the idle timeout. Spend is exact.
  6. Redis down: gateway-rs calls the synchronous finalize with the event id
     (``write_source=sync_fallback``); the System Status payload counts it. The same
     event arriving later through the stream (an XADD whose reply was lost) is a
     duplicate and only clears its pending spend.
  7. A write that can never succeed (deleted route) is dead-lettered; it is listed,
     replayed (and dead-lettered again), then discarded with its pending spend.
  8. Route results: a queued success older than the route's last failure is skipped;
     a newer one clears the failure.
  9. Decision records (W5-B): the pre-call guardrail events of a request Rust decided
     ride on its finalize (one entry, one transaction) and are linked to its run. A
     request with no finalize sends them as kind ``decision``: before or after a
     finalize they end up linked to the run; a redelivered decision is a duplicate.
 10. Reconciliation removes pending spend whose write landed and expires day-old
     orphans; trimming removes only acknowledged entries.

Everything created is removed at the end.

Usage:
    cd apps/api && uv run alembic upgrade head && cd ../..
    DATABASE_URL=... REDIS_URL=... uv run pytest tests/e2e/test_gateway_writes.py -m inproc
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ADMIN_SECRET = os.environ.setdefault("ADMIN_SECRET", "verify-gateway-writes-admin-secret")
os.environ.setdefault("SECRET_KEY", "verify-gateway-writes-secret-key-0123456789")
os.environ.setdefault("ENVIRONMENT", "development")

REPO_ROOT = Path(__file__).resolve().parents[2]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

import httpx  # noqa: E402
import pytest  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []

ADMIN = (
    {"X-Gateway-Internal-Token": os.environ["GATEWAY_INTERNAL_TOKEN"]}
    if os.environ.get("GATEWAY_INTERNAL_TOKEN")
    else {"X-Admin-Secret": ADMIN_SECRET}
)
PRICE_IN, PRICE_OUT = Decimal("1.00"), Decimal("2.00")  # USD per million tokens
USAGE = {"prompt_tokens": 1000, "completion_tokens": 500}
CALL_COST = Decimal("0.002")  # 1000 * 1/1e6 + 500 * 2/1e6


def check(name: str, condition: bool, detail: Any = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"  ✓ {name}")
    else:
        FAILED.append(name)
        print(f"  ✗ {name}  {detail}")


def emit_script() -> str:
    """The Lua script gateway-rs runs to queue a write (one source of truth)."""
    source = (REPO_ROOT / "apps" / "gateway-rs" / "src" / "writes.rs").read_text(encoding="utf-8")
    match = re.search(r'const EMIT_SCRIPT: &str = r#"(.*?)"#;', source, re.S)
    assert match, "EMIT_SCRIPT not found in writes.rs"
    return match.group(1)


class Gateway:
    """What gateway-rs does after the provider answers, in Python: price the call from
    the preflight spend plan and queue it with the gateway's own script."""

    def __init__(self, redis: Any, stream: str) -> None:
        self.redis = redis
        self.stream = stream
        self.script = emit_script()

    def counters(self, pre: dict[str, Any], route_id: str, usage: dict[str, int]) -> dict:
        step = ((pre.get("spend_plan") or {}).get("steps") or {}).get(route_id) or {}
        cost = None
        if step.get("input_per_1m") is not None:
            cost = (
                usage["prompt_tokens"] * Decimal(step["input_per_1m"])
                + usage["completion_tokens"] * Decimal(step["output_per_1m"])
            ) / Decimal(1_000_000)
        now = datetime.now(UTC)
        base = f"rl:costcap:{pre['workspace_id']}:{route_id}"
        return {
            "budget_keys": list(step.get("budget_keys") or []) if cost else [],
            "cost": f"{cost:.8f}" if cost else "",
            "costcap_keys": [f"{base}:d:{now:%Y%m%d}", f"{base}:m:{now:%Y%m}"],
        }

    async def emit(
        self, kind: str, event_id: str, body: dict[str, Any], counters: dict | None = None
    ) -> str:
        c = counters or {"budget_keys": [], "cost": "", "costcap_keys": []}
        at_ms = int(time.time() * 1000)
        keys = [self.stream, *c["budget_keys"], *c["costcap_keys"]]
        args: list[Any] = [
            10_000,
            len(c["budget_keys"]),
            event_id,
            c["cost"],
            at_ms,
            USAGE["prompt_tokens"],
            USAGE["completion_tokens"],
            3600,
            60,
            f"{at_ms / 1000:.3f}",
            2 * 24 * 3600,
            "kind",
            kind,
            "event_id",
            event_id,
            "at_ms",
            str(at_ms),
            "body",
            json.dumps(body),
        ]
        if counters is not None:
            args += [
                "counters",
                json.dumps({"budget_keys": c["budget_keys"], "costcap_keys": c["costcap_keys"]}),
            ]
        return str(await self.redis.eval(self.script, len(keys), *keys, *args))


async def scenario() -> list[str]:
    from redis.asyncio import Redis  # noqa: PLC0415
    from runledger_api.core.config import settings  # noqa: PLC0415
    from runledger_api.core.db import AsyncSessionLocal, engine  # noqa: PLC0415
    from runledger_api.main import app  # noqa: PLC0415
    from runledger_api.models.budgets import Budget, BudgetSpend  # noqa: PLC0415
    from runledger_api.models.events import AgentRun, ProviderCall, Span  # noqa: PLC0415
    from runledger_api.models.gateway import (  # noqa: PLC0415
        GatewayRequest,
        GatewayRoute,
        GatewayWriteEvent,
    )
    from runledger_api.models.guardrails import GuardrailEvent  # noqa: PLC0415
    from runledger_api.models.metering import ProviderPricing  # noqa: PLC0415
    from runledger_api.models.tenant import (  # noqa: PLC0415
        ApiKey,
        EnvironmentEnum,
        Tenant,
        Workspace,
    )
    from runledger_api.services import gateway_writes  # noqa: PLC0415
    from runledger_api.services.auth import generate_api_key  # noqa: PLC0415
    from runledger_api.services.budgets import (  # noqa: PLC0415
        get_budget_spend,
        invalidate_workspace_budgets_cache,
        pending_spend_key,
    )
    from runledger_api.workers import gateway_writer  # noqa: PLC0415
    from sqlalchemy import delete, func, select  # noqa: PLC0415
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: PLC0415

    engine.sync_engine.echo = False
    suffix = uuid.uuid4().hex[:8]
    settings.gateway_write_stream = f"rl:test:gateway-writes:{suffix}"
    settings.gateway_write_claim_idle_ms = 300
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    gw = Gateway(redis, settings.gateway_write_stream)
    feature = f"w5d-{suffix}"
    model = f"gpt-w5d-{suffix}"

    async with AsyncSessionLocal() as db:
        tenant = Tenant(slug=f"w5d-{suffix}", name="W5-D verify")
        db.add(tenant)
        await db.flush()
        ws = Workspace(tenant_id=tenant.id, name=f"w5d-{suffix}")
        db.add(ws)
        await db.flush()
        raw_key, key_hash, key_prefix = generate_api_key(EnvironmentEnum.dev)
        key = ApiKey(
            workspace_id=ws.id,
            key_hash=key_hash,
            key_prefix=key_prefix,
            name="w5d-verify",
            scopes=["gateway", "read", "write"],
        )
        db.add(key)
        route = GatewayRoute(
            workspace_id=ws.id,
            alias=f"chat-{suffix}",
            provider="openai",
            target_model=model,
            priority=1,
            cooldown_seconds=60,
        )
        db.add(route)
        db.add(
            ProviderPricing(
                provider="openai",
                model=model,
                input_cost_per_1m=PRICE_IN,
                output_cost_per_1m=PRICE_OUT,
                effective_from=datetime.now(UTC) - timedelta(days=1),
            )
        )
        budget = Budget(
            workspace_id=ws.id,
            scope_type="feature_tag",
            scope_id=feature,
            period_type="monthly",
            limit_usd=Decimal("100"),
            action="notify",
        )
        db.add(budget)
        await db.commit()
        ws_id, tenant_id, route_id, budget_id = ws.id, tenant.id, route.id, budget.id
        key_id = key.id
    await invalidate_workspace_budgets_cache(redis, ws_id)
    bearer = {"Authorization": f"Bearer {raw_key}"}

    async def budget_spend() -> Decimal:
        return await get_budget_spend(redis, budget_id, "monthly", db=None) + Decimal(0)

    async def durable_spend() -> Decimal:
        async with AsyncSessionLocal() as db:
            value = (
                await db.execute(
                    select(func.coalesce(func.sum(BudgetSpend.spend_usd), 0)).where(
                        BudgetSpend.budget_id == budget_id
                    )
                )
            ).scalar_one()
        return Decimal(str(value))

    async def runs() -> int:
        async with AsyncSessionLocal() as db:
            return int(
                (
                    await db.execute(
                        select(func.count())
                        .select_from(AgentRun)
                        .where(AgentRun.workspace_id == ws_id, AgentRun.feature_tag == feature)
                    )
                ).scalar_one()
            )

    async def pending_fields() -> dict[str, str]:
        pk = datetime.now(UTC).strftime("%Y-%m")
        return dict(await redis.hgetall(pending_spend_key(budget_id, pk)))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://verify") as client:

        async def preflight() -> dict[str, Any]:
            resp = await client.post(
                "/gateway/runtime/internal/preflight",
                headers=ADMIN,
                json={
                    "raw_key": raw_key,
                    "body": {
                        "model": f"chat-{suffix}",
                        "messages": [{"role": "user", "content": "hi"}],
                        "metadata": {"feature_tag": feature},
                        "cache": False,
                    },
                    "client_ip": "127.0.0.1",
                },
            )
            assert resp.status_code == 200, resp.text[:300]
            return resp.json()

        def finalize_body(pre: dict[str, Any]) -> dict[str, Any]:
            return {
                "workspace_id": pre["workspace_id"],
                "route_id": str(route_id),
                "api_key_id": pre.get("api_key_id"),
                "model_requested": f"chat-{suffix}",
                "prepared_messages": pre["prepared_messages"],
                "response_json": {
                    "id": f"resp-{uuid.uuid4().hex[:6]}",
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": USAGE,
                },
                "request_metadata": {"feature_tag": feature},
                "request_tags": pre.get("request_tags") or [],
                "latency_ms": 5,
                "total_wall_ms": 7,
                "cache": False,
                "guardrails_enabled": pre.get("guardrails_enabled", True),
                "request_id": pre.get("request_id"),
                "decision": pre.get("decision"),
                "write_source": "stream",
            }

        async def queue_finalize() -> tuple[str, dict[str, Any]]:
            pre = await preflight()
            event_id = str(uuid.uuid4())
            counters = gw.counters(pre, str(route_id), USAGE)
            await gw.emit("finalize", event_id, finalize_body(pre), counters)
            return event_id, pre

        print("\n[1] preflight spend plan")
        pre = await preflight()
        step = (pre.get("spend_plan") or {}).get("steps", {}).get(str(route_id)) or {}
        check(
            "plan prices the route",
            Decimal(str(step.get("input_per_1m"))) == PRICE_IN
            and Decimal(str(step.get("output_per_1m"))) == PRICE_OUT,
            step,
        )
        pk = datetime.now(UTC).strftime("%Y-%m")
        check(
            "plan names the feature budget's pending key",
            step.get("budget_keys") == [pending_spend_key(budget_id, pk)],
            step,
        )
        check(
            "no response guardrails → finalize may be queued", pre.get("post_call_checks") is False
        )
        check("no tool policies", pre.get("tool_call_rules") is False)

        print("\n[2] queued finalize: enforcement sees the spend before the durable write")
        await gateway_writer.ensure_group(redis)
        event_1 = str(uuid.uuid4())
        counters = gw.counters(pre, str(route_id), USAGE)
        await gw.emit("finalize", event_1, finalize_body(pre), counters)
        check(
            "budget reads the pending cost", await budget_spend() == CALL_COST, await budget_spend()
        )
        got = await client.get(f"/budgets/{budget_id}", headers=bearer)
        check(
            "GET /budgets/{id} includes it",
            got.status_code == 200
            and Decimal(str(got.json().get("current_spend_usd"))) == CALL_COST,
            got.text[:200],
        )
        check("nothing durable yet", await durable_spend() == 0)

        print("\n[3] the writer records it once")
        consumer_a = f"verify-a-{suffix}"
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        stats = await gateway_writer.process(factory, redis, entries)
        check("recorded", stats["recorded"] == 1, stats)
        check("durable spend = the call's cost", await durable_spend() == CALL_COST)
        check("pending entry cleared", not await pending_fields(), await pending_fields())
        check("budget reads the cost once", await budget_spend() == CALL_COST, await budget_spend())
        check("one run", await runs() == 1)
        async with AsyncSessionLocal() as db:
            row = await db.get(GatewayWriteEvent, uuid.UUID(event_1))
            request_row = await db.get(GatewayRequest, uuid.UUID(pre["request_id"]))
        check("event key recorded (source=stream)", row is not None and row.source == "stream")
        check(
            "request row completed with tokens",
            request_row is not None and request_row.input_tokens == USAGE["prompt_tokens"],
        )
        info = await redis.xpending(settings.gateway_write_stream, settings.gateway_write_group)
        check("entry acknowledged", int(info["pending"]) == 0, info)

        print("\n[4] redelivery: written, crashed before XACK, claimed again")
        event_2, _ = await queue_finalize()
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        result = await gateway_writer.handle_entry(factory, redis, entries[0][1])
        check("first delivery recorded (not acknowledged)", result == "recorded", result)
        await asyncio.sleep(0.4)  # past the claim idle time
        claimed = await gateway_writer.claim_stale(redis, f"verify-b-{suffix}")
        check("another writer claims it", [e[0] for e in claimed] == [entries[0][0]], claimed)
        stats = await gateway_writer.process(factory, redis, claimed)
        check("redelivery is a duplicate", stats["duplicate"] == 1, stats)
        check("spend counted once (2 calls)", await durable_spend() == 2 * CALL_COST)
        check("budget exact (2 calls)", await budget_spend() == 2 * CALL_COST, await budget_spend())
        check("two runs", await runs() == 2)

        print("\n[5] writer crash mid-batch")
        for _ in range(3):
            await queue_finalize()
        check("pending spend for 3 queued calls", await budget_spend() == 5 * CALL_COST)
        batch = await gateway_writer.read_new(redis, consumer_a, 100)
        check("writer A reads 3", len(batch) == 3, len(batch))
        await gateway_writer.process(factory, redis, batch[:1])  # then A dies
        await asyncio.sleep(0.4)
        claimed = await gateway_writer.claim_stale(redis, f"verify-c-{suffix}")
        check("writer C claims the other 2", len(claimed) == 2, claimed)
        stats = await gateway_writer.process(factory, redis, claimed)
        check("both recorded", stats["recorded"] == 2, stats)
        check("durable spend exact (5 calls)", await durable_spend() == 5 * CALL_COST)
        check("budget exact (5 calls)", await budget_spend() == 5 * CALL_COST, await budget_spend())
        check("five runs", await runs() == 5)
        check("no pending spend left", not await pending_fields(), await pending_fields())

        print("\n[6] Redis down: synchronous fallback, then the lost-reply duplicate")
        pre = await preflight()
        event_6 = str(uuid.uuid4())
        body = {**finalize_body(pre), "event_id": event_6, "write_source": "sync_fallback"}
        resp = await client.post("/gateway/runtime/internal/finalize", headers=ADMIN, json=body)
        check("sync finalize 200", resp.status_code == 200, resp.text[:200])
        check("recorded synchronously (6 calls)", await durable_spend() == 6 * CALL_COST)
        resp = await client.post("/gateway/runtime/internal/finalize", headers=ADMIN, json=body)
        check("a retried sync finalize is a no-op", await durable_spend() == 6 * CALL_COST)
        await gw.emit(
            "finalize", event_6, finalize_body(pre), gw.counters(pre, str(route_id), USAGE)
        )
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        stats = await gateway_writer.process(factory, redis, entries)
        check("the same event via the stream is a duplicate", stats["duplicate"] == 1, stats)
        check("durable spend unchanged (6 calls)", await durable_spend() == 6 * CALL_COST)
        check("its pending spend is cleared", await budget_spend() == 6 * CALL_COST)
        check("six runs", await runs() == 6)
        async with AsyncSessionLocal() as db:
            status = await gateway_writes.stream_status(db, redis)
        check(
            "status counts the sync fallback",
            (status.get("sync_fallbacks_1h") or 0) >= 1
            and (status.get("stream_writes_1h") or 0) >= 5,
            status,
        )
        check("status: consumers listed", len(status.get("consumers") or []) >= 1, status)

        print("\n[7] dead letters")
        pre = await preflight()
        bad = {**finalize_body(pre), "route_id": str(uuid.uuid4())}
        event_7 = str(uuid.uuid4())
        await gw.emit("finalize", event_7, bad, gw.counters(pre, str(route_id), USAGE))
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        stats = await gateway_writer.process(factory, redis, entries)
        check("unknown route → dead letter", stats["dead_lettered"] == 1, stats)
        letters = await gateway_writes.list_dead_letters(redis)
        check("dead letter listed", [d["event_id"] for d in letters] == [event_7], letters)
        check("its pending spend stays counted", await budget_spend() == 7 * CALL_COST)
        replayed = await gateway_writes.replay_dead_letter(redis, letters[0]["id"])
        check(
            "replay queues it again", replayed and not await gateway_writes.list_dead_letters(redis)
        )
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        await gateway_writer.process(factory, redis, entries)
        letters = await gateway_writes.list_dead_letters(redis)
        check("still failing → dead-lettered again", len(letters) == 1, letters)
        discarded = await gateway_writes.discard_dead_letter(redis, letters[0]["id"])
        check("discarded", discarded and not await gateway_writes.list_dead_letters(redis))
        check("discard removes its pending spend", await budget_spend() == 6 * CALL_COST)

        print("\n[8] route results")
        from runledger_api.routers.gateway_runtime import apply_route_result  # noqa: PLC0415
        from runledger_api.schemas.gateway import (  # noqa: PLC0415
            GatewayRuntimeRouteResultRequest,
        )

        stale_ms = int(time.time() * 1000) - 5_000
        async with factory() as db:
            await apply_route_result(
                db,
                GatewayRuntimeRouteResultRequest(
                    route_id=route_id, success=False, transient=True, error_detail="HTTP 503"
                ),
            )
        await gw.emit(
            "route_result",
            str(uuid.uuid4()),
            {"route_id": str(route_id), "success": True, "transient": False, "at_ms": stale_ms},
        )
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        await gateway_writer.process(factory, redis, entries)
        async with AsyncSessionLocal() as db:
            r = await db.get(GatewayRoute, route_id)
        check(
            "a stale queued success keeps the cooldown",
            r is not None and r.cooldown_until is not None and r.consecutive_health_failures == 1,
        )
        await gw.emit(
            "route_result",
            str(uuid.uuid4()),
            {"route_id": str(route_id), "success": True, "transient": False},
        )
        entries = await gateway_writer.read_new(redis, consumer_a, 100)
        await gateway_writer.process(factory, redis, entries)
        async with AsyncSessionLocal() as db:
            r = await db.get(GatewayRoute, route_id)
        check(
            "a newer success clears it",
            r is not None and r.cooldown_until is None and not r.consecutive_health_failures,
        )

        print("\n[9] decision records (W5-B): guardrail events through the stream")
        rule_id = str(uuid.uuid4())

        def decision_body(request_id: str) -> dict[str, Any]:
            return {
                "workspace_id": str(ws_id),
                "api_key_id": str(key_id),
                "stamp_last_used": False,
                "guardrail_events": [
                    {
                        "guardrail_rule_id": rule_id,
                        "guardrail_name": "w5b verify",
                        "decision": "allow",
                        "mode": "pre_call",
                        "gateway_request_id": request_id,
                        "workflow": feature,
                        "model": model,
                    }
                ],
            }

        async def events_for(request_id: str) -> list[Any]:
            async with AsyncSessionLocal() as db:
                return list(
                    (
                        await db.execute(
                            select(GuardrailEvent).where(
                                GuardrailEvent.gateway_request_id == uuid.UUID(request_id)
                            )
                        )
                    ).scalars()
                )

        async def run_of(request_id: str) -> uuid.UUID | None:
            async with AsyncSessionLocal() as db:
                row = await db.get(GatewayRequest, uuid.UUID(request_id))
            return row.run_id if row is not None else None

        async def drain() -> dict[str, int]:
            entries = await gateway_writer.read_new(redis, consumer_a, 100)
            return await gateway_writer.process(factory, redis, entries)

        # the usual path: the record rides on the request's finalize
        pre_c = await preflight()
        await gw.emit(
            "finalize",
            str(uuid.uuid4()),
            {**finalize_body(pre_c), "decision_record": decision_body(pre_c["request_id"])},
            gw.counters(pre_c, str(route_id), USAGE),
        )
        stats = await drain()
        check("finalize with its decision record recorded", stats["recorded"] == 1, stats)
        events_c = await events_for(pre_c["request_id"])
        run_c = await run_of(pre_c["request_id"])
        check(
            "finalize-carried event linked to the run",
            len(events_c) == 1 and run_c is not None and events_c[0].run_id == run_c,
            [(e.run_id, run_c) for e in events_c],
        )
        # a lone decision queued before a finalize
        pre_a = await preflight()
        decision_a = str(uuid.uuid4())
        await gw.emit("decision", decision_a, decision_body(pre_a["request_id"]))
        await gw.emit(
            "finalize",
            str(uuid.uuid4()),
            finalize_body(pre_a),
            gw.counters(pre_a, str(route_id), USAGE),
        )
        # finalize recorded first, the decision later (another writer was faster)
        pre_b = await preflight()
        await gw.emit(
            "finalize",
            str(uuid.uuid4()),
            finalize_body(pre_b),
            gw.counters(pre_b, str(route_id), USAGE),
        )
        stats = await drain()
        check("decision + 2 finalizes recorded", stats["recorded"] == 3, stats)
        await gw.emit("decision", str(uuid.uuid4()), decision_body(pre_b["request_id"]))
        stats = await drain()
        check("late decision recorded", stats["recorded"] == 1, stats)
        events_a = await events_for(pre_a["request_id"])
        events_b = await events_for(pre_b["request_id"])
        run_a, run_b = await run_of(pre_a["request_id"]), await run_of(pre_b["request_id"])
        check(
            "decision before finalize: event linked to the run",
            len(events_a) == 1 and run_a is not None and events_a[0].run_id == run_a,
            [(e.run_id, run_a) for e in events_a],
        )
        check(
            "decision after finalize: event linked to the run",
            len(events_b) == 1 and run_b is not None and events_b[0].run_id == run_b,
            [(e.run_id, run_b) for e in events_b],
        )
        check(
            "event carries key and workflow",
            bool(events_a) and events_a[0].api_key_id == key_id and events_a[0].workflow == feature,
        )
        await gw.emit("decision", decision_a, decision_body(pre_a["request_id"]))
        stats = await drain()
        check("redelivered decision is a duplicate", stats["duplicate"] == 1, stats)
        check("no second event", len(await events_for(pre_a["request_id"])) == 1)
        async with AsyncSessionLocal() as db:
            claimed = await db.get(GatewayWriteEvent, uuid.UUID(decision_a))
        check(
            "decision event key recorded (kind=decision)",
            claimed is not None and claimed.kind == "decision" and claimed.source == "stream",
        )

        print("\n[10] reconciliation and trimming")
        key = pending_spend_key(budget_id, pk)
        old_ms = int(time.time() * 1000) - (gateway_writes.PENDING_MAX_AGE_S + 60) * 1000
        orphan = str(uuid.uuid4())
        await redis.hset(key, event_1, f"0.00200000:{int(time.time() * 1000)}")  # landed
        await redis.hset(key, orphan, f"0.00100000:{old_ms}")  # never landed, a day old
        live = str(uuid.uuid4())
        await redis.hset(key, live, f"0.00050000:{int(time.time() * 1000)}")  # still queued
        async with AsyncSessionLocal() as db:
            result = await gateway_writes.reconcile(db, redis)
        fields = await pending_fields()
        check("recorded event's pending entry removed", event_1 not in fields, result)
        check("day-old orphan expired", orphan not in fields, result)
        check("a live entry stays counted", live in fields, fields)
        await redis.hdel(key, live)
        await gateway_writer.maintain(redis)
        length = int(await redis.xlen(settings.gateway_write_stream))
        check("acknowledged entries trimmed", length == 0, length)

    # ── Cleanup ───────────────────────────────────────────────────────────────
    async with AsyncSessionLocal() as db:
        run_ids = select(AgentRun.id).where(AgentRun.workspace_id == ws_id)
        await db.execute(delete(ProviderCall).where(ProviderCall.workspace_id == ws_id))
        await db.execute(delete(Span).where(Span.run_id.in_(run_ids)))
        await db.execute(delete(AgentRun).where(AgentRun.workspace_id == ws_id))
        await db.execute(delete(GuardrailEvent).where(GuardrailEvent.workspace_id == ws_id))
        await db.execute(delete(GatewayRequest).where(GatewayRequest.workspace_id == ws_id))
        await db.execute(delete(GatewayWriteEvent).where(GatewayWriteEvent.workspace_id == ws_id))
        await db.execute(delete(BudgetSpend).where(BudgetSpend.budget_id == budget_id))
        await db.execute(delete(Budget).where(Budget.workspace_id == ws_id))
        await db.execute(delete(GatewayRoute).where(GatewayRoute.workspace_id == ws_id))
        await db.execute(delete(ProviderPricing).where(ProviderPricing.model == model))
        await db.execute(delete(ApiKey).where(ApiKey.workspace_id == ws_id))
        await db.execute(delete(Workspace).where(Workspace.id == ws_id))
        await db.execute(delete(Tenant).where(Tenant.id == tenant_id))
        await db.commit()
    await redis.delete(
        settings.gateway_write_stream,
        gateway_writes.dead_letter_key(),
        gateway_writes.attempts_key(),
    )
    async for k in redis.scan_iter(match=f"rl:costcap:{ws_id}:*"):
        await redis.delete(k)
    await redis.aclose()
    await engine.dispose()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return FAILED


@pytest.mark.inproc
def test_gateway_writes() -> None:
    """Runs the API and the gateway writer in process against a throwaway database."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    print("\n[W5-D] gateway async write path")
    failures = asyncio.run(scenario())
    assert not failures, f"failed: {failures}"
