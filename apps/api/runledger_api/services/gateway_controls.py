"""
Gateway runtime control checks.

  check_cost_cap        — daily/monthly USD spend vs route limits (429 on breach); token
                          totals come from Redis counters seeded from Postgres
  queue_route_usage /   — add a committed request's tokens to those counters
  commit_with_route_usage
  key_tier_breach       — the API key's budget tier spend limit (checked in preflight
                          through services.budgets.check_request_budgets)
  enforce_runaway_hold  — 429 for a run or session the runaway detector holds
  check_per_user_rpm    — atomic Redis sliding window per (workspace, end user or key, route)
  spend_refusal         — the one 429 every spend control answers with

Spend controls (Wave 3.5 item 26). There is one spend model, with four controls checked
in a fixed order in preflight (docs/finops/budgets.mdx, "Spend controls"):

  1. budgets that match the request (workspace, end_user, feature_tag, app, api_key,
     access_group): block / throttle / downgrade / fallback / notify;
  2. the key's budget-tier spend cap (a per-key cap set by the tier template): block;
  3. the calling agent's monthly envelope (``services.agent_policy``): block;
  4. per candidate route: the route's daily/monthly cost cap, then model and
     provider_profile budgets. These skip the route, so traffic falls back; 429 only
     when no route is left.

Every refusal is a 429 with ``X-RunLedger-Spend-Control`` naming the control that
decided (``budget`` / ``key_tier`` / ``agent_envelope`` / ``route_cap``) next to the detailed
``X-Cost-Cap-Reason``.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import structlog
from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.gateway import GatewayRequest, GatewayRoute

log = structlog.get_logger()

SPEND_CONTROL_HEADER = "X-RunLedger-Spend-Control"
SPEND_CONTROLS = ("budget", "key_tier", "agent_envelope", "route_cap")


def spend_refusal(
    control: str,
    detail: str,
    *,
    reason: str,
    budget_id: str | None = None,
    retry_after: str | None = None,
) -> HTTPException:
    """The 429 for a spend control (see the module docstring). ``reason`` is the
    ``X-Cost-Cap-Reason`` value (``budget_exceeded``, ``budget_tier_exceeded``,
    ``daily_limit_exceeded``, …)."""
    assert control in SPEND_CONTROLS, control
    headers = {"X-Cost-Cap-Reason": reason, SPEND_CONTROL_HEADER: control}
    if budget_id:
        headers["X-Budget-Id"] = budget_id
    if retry_after:
        headers["Retry-After"] = retry_after
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail, headers=headers)


def budget_check_refusal(check: Any, detail: str, retry_after: str | None = None) -> HTTPException:
    """``spend_refusal`` for a failed ``check_request_budgets`` result: a key-tier breach
    (reason ``budget_tier:<name>``) or a budget row."""
    tier = str(getattr(check, "reason", "") or "")
    if tier.startswith("budget_tier:"):
        return spend_refusal(
            "key_tier",
            f"Key budget tier spend cap reached ({tier})",
            reason="budget_tier_exceeded",
            retry_after=retry_after,
        )
    return spend_refusal(
        "budget",
        detail,
        reason="budget_exceeded",
        budget_id=getattr(check, "budget_id", None),
        retry_after=retry_after,
    )


# Providers that run on your own hardware: with no pricing row they cost nothing, so
# their calls don't count toward cost caps. Hosted models are never given an invented
# price (review G-17).
LOCAL_PROVIDERS = frozenset({"ollama", "vllm", "local", "lmstudio", "llamacpp"})


async def _route_cost(
    db: AsyncSession,
    row: Any,
    *,
    provider: str | None,
    model: str | None,
    workspace_id: uuid.UUID,
) -> Decimal:
    """USD cost of a route's token totals, priced exactly like the ledger:
    ``services.pricing.calculate_cost`` with this workspace's pricing override first
    (review F-14). Local providers without a price cost 0."""
    from runledger_api.services.pricing import calculate_cost  # noqa: PLC0415

    cost = None
    if provider and model:
        cost = await calculate_cost(
            db,
            provider=provider,
            model=model,
            input_tokens=int(row.total_input or 0),
            output_tokens=int(row.total_output or 0),
            workspace_id=workspace_id,
        )
    return cost if cost is not None else Decimal("0")


async def _lookup_model_rates(
    db: AsyncSession,
    model: str | None,
    provider: str | None,
    workspace_id: uuid.UUID | None = None,
) -> tuple[Decimal, Decimal] | None:
    """(input, output) USD per 1M tokens for the route's provider/model, resolved like
    the ledger (``services.pricing``: this workspace's override, then the global row).

    Local providers with no pricing row cost 0. Returns None for an unpriced hosted
    model, so a cap is never enforced against a made-up price (review G-17)."""
    from runledger_api.services.pricing import _get_pricing  # noqa: PLC0415

    pricing = None
    if model and provider:
        pricing = await _get_pricing(db, provider, model, datetime.now(UTC), workspace_id)
    if pricing is not None:
        return pricing.input_cost_per_1m, pricing.output_cost_per_1m
    if (provider or "").lower() in LOCAL_PROVIDERS:
        return Decimal("0"), Decimal("0")
    return None


async def cost_cap_pricing_error(
    db: AsyncSession,
    *,
    provider: str | None,
    model: str | None,
    workspace_id: uuid.UUID,
) -> str | None:
    """Why a cost cap can't be enforced on this route (no price for a hosted model),
    or None when it can. Checked when a cap is saved (review G-17)."""
    if await _lookup_model_rates(db, model, provider, workspace_id) is not None:
        return None
    return (
        f"No pricing for {provider}/{model}; add a provider price for this model before "
        "setting a cost cap on the route"
    )


def _seconds_until(when: Any, now: Any) -> str:
    """Retry-After value: whole seconds from ``now`` until ``when`` (at least 1)."""
    return str(max(1, int((when - now).total_seconds())))


def _next_month(month_start: Any) -> Any:
    """First instant of the month after ``month_start``."""
    if month_start.month == 12:
        return month_start.replace(year=month_start.year + 1, month=1)
    return month_start.replace(month=month_start.month + 1)


# ── Route cost-cap counters (review cd:gw-perf) ───────────────────────────────
#
# A route's daily and monthly token totals live in two Redis hashes ({in, out}). The
# first check after a miss seeds a hash from Postgres (the durable record: the
# gateway_requests rows); every recorded request then adds its tokens, but only to a
# hash that is already seeded, so a counter never starts from zero.
#
# A seed must count each request exactly once (Wave 3.5 item 13): either in the Postgres
# sum or as an increment. ``commit_with_route_usage`` puts an in-flight marker on the
# counter just before the request's row commits and swaps it for the increment, in one
# script, right after. A seed is written only if no marker is present and no increment
# arrived since the seeder read the counter's version (before its Postgres query).
# Otherwise the seed is dropped: that check uses the Postgres totals and the next one
# seeds again. Markers left by a crashed process are ignored after a minute, and seeds
# expire after an hour as a backstop for lost increments.

COST_CAP_SEED_TTL_S = 3600

# How long an in-flight marker can hold back a seed (a process that died mid-commit).
COST_CAP_INFLIGHT_TTL_S = 60

# KEYS = counter hashes; ARGV = {marker, now, marker_ttl}. Runs just before the commit.
_MARK_INFLIGHT = """
for i = 1, #KEYS do
  local p = KEYS[i] .. ':p'
  redis.call('ZADD', p, ARGV[2], ARGV[1])
  redis.call('EXPIRE', p, tonumber(ARGV[3]))
end
return 1
"""

# KEYS = counter hashes; ARGV = {input_tokens, output_tokens, version_ttl, marker}. Clears
# the marker and adds the tokens. An unseeded hash is not created; its version key
# ("<hash>:v") is bumped, which makes a seeder working on it right now drop its result.
_INCR_IF_SEEDED = """
for i = 1, #KEYS do
  if ARGV[4] ~= '' then redis.call('ZREM', KEYS[i] .. ':p', ARGV[4]) end
  if redis.call('EXISTS', KEYS[i]) == 1 then
    redis.call('HINCRBY', KEYS[i], 'in', ARGV[1])
    redis.call('HINCRBY', KEYS[i], 'out', ARGV[2])
  else
    local v = KEYS[i] .. ':v'
    redis.call('INCR', v)
    redis.call('EXPIRE', v, tonumber(ARGV[3]))
  end
end
return 1
"""

# KEYS = {hash, version key, marker set}; ARGV = {in, out, ttl, version read before the
# Postgres query, oldest live marker time}. Returns {in, out} as stored, or
# {false, false} when the seed was dropped.
_SEED_IF_UNCHANGED = """
if redis.call('EXISTS', KEYS[1]) == 0 then
  redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', ARGV[5])
  if (redis.call('GET', KEYS[2]) or '') ~= ARGV[4] or redis.call('ZCARD', KEYS[3]) > 0 then
    return {false, false}
  end
  redis.call('HSET', KEYS[1], 'in', ARGV[1], 'out', ARGV[2])
  redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
end
return redis.call('HMGET', KEYS[1], 'in', 'out')
"""

_PENDING_USAGE_KEY = "rl_costcap_pending"


def cost_cap_counter_keys(
    workspace_id: uuid.UUID | str, route_id: uuid.UUID | str, when: datetime
) -> tuple[str, str]:
    """(daily, monthly) Redis hash keys for a route's token totals at ``when`` (UTC)."""
    base = f"rl:costcap:{workspace_id}:{route_id}"
    return f"{base}:d:{when:%Y%m%d}", f"{base}:m:{when:%Y%m}"


def queue_route_usage(
    db: AsyncSession,
    workspace_id: uuid.UUID | str,
    route_id: uuid.UUID | str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    status: str | None = None,
    when: datetime | None = None,
) -> None:
    """Remember a recorded request's tokens until its transaction commits.

    Commit with :func:`commit_with_route_usage`, which applies it. A rolled-back request
    never counts."""
    if route_id is None or status == "cache_hit":
        return
    if not int(input_tokens or 0) and not int(output_tokens or 0):
        return
    pending = db.sync_session.info.setdefault(_PENDING_USAGE_KEY, [])
    pending.append((workspace_id, route_id, input_tokens, output_tokens, when))


async def commit_with_route_usage(db: AsyncSession, *, redis: Any = None) -> None:
    """``db.commit()``, then add the usage queued on this session to the counters.

    See the section comment: the in-flight marker goes on before the commit and comes off
    with the increment. Redis errors never fail the request."""
    pending = db.sync_session.info.pop(_PENDING_USAGE_KEY, None) or []
    marked: list[tuple[Any, str]] = []
    for item in pending:
        marker = uuid.uuid4().hex
        marked.append((item, marker))
        try:
            if redis is None:
                from runledger_api.core.redis import get_redis  # noqa: PLC0415

                redis = await get_redis()
            keys = cost_cap_counter_keys(item[0], item[1], item[4] or datetime.now(UTC))
            await redis.eval(_MARK_INFLIGHT, 2, *keys, marker, time.time(), COST_CAP_INFLIGHT_TTL_S)
        except Exception:  # noqa: BLE001
            log.warning("gateway_cost_cap_counter_mark_failed", route_id=str(item[1]))
    await db.commit()
    for (workspace_id, route_id, tokens_in, tokens_out, when), marker in marked:
        await note_route_usage(
            workspace_id,
            route_id,
            tokens_in,
            tokens_out,
            when=when,
            redis=redis,
            marker=marker,
        )


async def note_route_usage(
    workspace_id: uuid.UUID | str,
    route_id: uuid.UUID | str | None,
    input_tokens: int | None,
    output_tokens: int | None,
    *,
    status: str | None = None,
    when: datetime | None = None,
    redis: Any = None,
    marker: str = "",
) -> None:
    """Add one committed request's tokens to its route's cost-cap counters.

    Only call this once the request's row is committed (use ``queue_route_usage`` /
    ``commit_with_route_usage`` from inside a transaction). Cache hits don't count (the cap
    query never counted them). Redis errors are logged and ignored: the next seed from
    Postgres corrects the counter."""
    if route_id is None or status == "cache_hit":
        return
    tokens_in, tokens_out = int(input_tokens or 0), int(output_tokens or 0)
    if tokens_in == 0 and tokens_out == 0:
        return
    try:
        if redis is None:
            from runledger_api.core.redis import get_redis  # noqa: PLC0415

            redis = await get_redis()
        day_key, month_key = cost_cap_counter_keys(
            workspace_id, route_id, when or datetime.now(UTC)
        )
        await redis.eval(
            _INCR_IF_SEEDED,
            2,
            day_key,
            month_key,
            tokens_in,
            tokens_out,
            COST_CAP_SEED_TTL_S,
            marker,
        )
    except Exception:  # noqa: BLE001
        log.warning("gateway_cost_cap_counter_incr_failed", route_id=str(route_id))


async def _route_token_totals(
    db: AsyncSession,
    redis: Any,
    *,
    route_id: uuid.UUID,
    workspace_id: uuid.UUID,
    since: datetime,
    key: str,
) -> Any:
    """``total_input`` / ``total_output`` for a route since ``since``: from the Redis
    hash when seeded, else from Postgres (then seeding the hash if nothing was recorded
    while the sum ran)."""
    version = ""
    if redis is not None:
        try:
            cached = await redis.hmget(key, "in", "out")
            if cached and cached[0] is not None and cached[1] is not None:
                return SimpleNamespace(total_input=int(cached[0]), total_output=int(cached[1]))
            # Read before the Postgres query: the seed is dropped if it changes.
            version = str(await redis.get(f"{key}:v") or "")
        except Exception:  # noqa: BLE001
            log.warning("gateway_cost_cap_counter_read_failed", route_id=str(route_id))
            redis = None
    row = (
        await db.execute(
            select(
                func.sum(GatewayRequest.input_tokens).label("total_input"),
                func.sum(GatewayRequest.output_tokens).label("total_output"),
            ).where(
                GatewayRequest.route_id == route_id,
                GatewayRequest.workspace_id == workspace_id,
                GatewayRequest.created_at >= since,
                GatewayRequest.status != "cache_hit",
            )
        )
    ).one()
    totals = SimpleNamespace(
        total_input=int(row.total_input or 0), total_output=int(row.total_output or 0)
    )
    if redis is not None:
        try:
            stored = await redis.eval(
                _SEED_IF_UNCHANGED,
                3,
                key,
                f"{key}:v",
                f"{key}:p",
                totals.total_input,
                totals.total_output,
                COST_CAP_SEED_TTL_S,
                version,
                time.time() - COST_CAP_INFLIGHT_TTL_S,
            )
            # Another request may have seeded first; its totals are the shared truth.
            if stored and stored[0] is not None and stored[1] is not None:
                totals = SimpleNamespace(total_input=int(stored[0]), total_output=int(stored[1]))
            else:
                log.info("gateway_cost_cap_seed_dropped", route_id=str(route_id))
        except Exception:  # noqa: BLE001
            log.warning("gateway_cost_cap_counter_seed_failed", route_id=str(route_id))
    return totals


async def check_cost_cap(
    db: AsyncSession,
    route: GatewayRoute,
    workspace_id: uuid.UUID,
    redis: Any = None,
) -> None:
    """
    Raise HTTP 429 with X-Cost-Cap-Reason if the route's daily or monthly
    cost limit has been exceeded.  Skips if no limits are configured.

    With ``redis`` the token totals come from the route's Redis counters (seeded from
    Postgres on a miss); without it they are summed in Postgres.
    """
    has_daily = route.daily_cost_limit_usd is not None
    has_monthly = route.monthly_cost_limit_usd is not None
    if not has_daily and not has_monthly:
        return

    from datetime import timedelta  # noqa: PLC0415

    rates = await _lookup_model_rates(
        db, getattr(route, "target_model", None), getattr(route, "provider", None), workspace_id
    )
    if rates is None:
        # Saving a cap requires a price, so this means the price was removed later:
        # skip rather than enforce against an invented one (review G-17).
        log.warning(
            "gateway_cost_cap_unpriced_model",
            route_id=str(route.id),
            provider=getattr(route, "provider", None),
            model=getattr(route, "target_model", None),
        )
        return
    provider = getattr(route, "provider", None)
    model = getattr(route, "target_model", None)

    now = datetime.now(UTC)
    today_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
    month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
    day_key, month_key = cost_cap_counter_keys(workspace_id, route.id, now)

    # Redis counters first (review cd:gw-perf); Postgres seeds them and stays the record.
    monthly_row = await _route_token_totals(
        db, redis, route_id=route.id, workspace_id=workspace_id, since=month_start, key=month_key
    )
    daily_row = await _route_token_totals(
        db, redis, route_id=route.id, workspace_id=workspace_id, since=today_start, key=day_key
    )

    if has_daily:
        daily_cost = await _route_cost(
            db, daily_row, provider=provider, model=model, workspace_id=workspace_id
        )
        if daily_cost >= route.daily_cost_limit_usd:  # type: ignore[operator]
            log.warning(
                "gateway_cost_cap_daily_exceeded",
                route_id=str(route.id),
                daily_cost=str(daily_cost),
                limit=str(route.daily_cost_limit_usd),
            )
            raise spend_refusal(
                "route_cap",
                "Daily cost cap reached for this route",
                reason="daily_limit_exceeded",
                retry_after=_seconds_until(today_start + timedelta(days=1), now),
            )

    if has_monthly:
        monthly_cost = await _route_cost(
            db, monthly_row, provider=provider, model=model, workspace_id=workspace_id
        )
        if monthly_cost >= route.monthly_cost_limit_usd:  # type: ignore[operator]
            log.warning(
                "gateway_cost_cap_monthly_exceeded",
                route_id=str(route.id),
                monthly_cost=str(monthly_cost),
                limit=str(route.monthly_cost_limit_usd),
            )
            raise spend_refusal(
                "route_cap",
                "Monthly cost cap reached for this route",
                reason="monthly_limit_exceeded",
                retry_after=_seconds_until(_next_month(month_start), now),
            )


# ── Budget tier spend (review cd:B-06) ────────────────────────────────────────

_TIER_CACHE_TTL = 30  # seconds


async def resolve_key_tier(db: AsyncSession, workspace_id: uuid.UUID, api_key_id: uuid.UUID) -> Any:
    """The tier that governs a key: its assigned tier when active, else the
    workspace default tier; None when neither exists.

    One resolver for every tier limit (review G-02): the spend cap here and the
    allowed_models / RPM / TPM limits in ``services.budget_tier_enforcement`` both go
    through ``budget_tier_enforcement.resolve_key_tier``."""
    from runledger_api.models.tenant import ApiKey  # noqa: PLC0415
    from runledger_api.services.budget_tier_enforcement import (  # noqa: PLC0415
        resolve_key_tier as _resolve_tier,
    )

    key = await db.get(ApiKey, api_key_id)
    tier_id = getattr(key, "budget_tier_id", None) if key is not None else None
    return await _resolve_tier(db, workspace_id, tier_id)


async def key_period_spend(
    db: AsyncSession, workspace_id: uuid.UUID, api_key_id: uuid.UUID, period_type: str
) -> Decimal:
    """The key's priced spend in the current period, across every route and source."""
    from runledger_api.models.events import ProviderCall  # noqa: PLC0415
    from runledger_api.services.budgets import period_window  # noqa: PLC0415

    start, end = period_window(period_type, datetime.now(UTC))
    stmt = select(func.coalesce(func.sum(ProviderCall.cost_usd), Decimal(0))).where(
        ProviderCall.workspace_id == workspace_id,
        ProviderCall.api_key_id == api_key_id,
        ProviderCall.cost_usd.is_not(None),
    )
    if start is not None and end is not None:
        stmt = stmt.where(ProviderCall.created_at >= start, ProviderCall.created_at < end)
    return Decimal((await db.execute(stmt)).scalar_one() or 0)


async def key_tier_breach(
    db: AsyncSession, redis: Any, workspace_id: uuid.UUID, api_key_id: uuid.UUID
) -> str | None:
    """``"budget_tier:<name>"`` when the key's tier spend limit is used up, else None.

    Fixes cd:B-06: the tier is the key's own (or the workspace default), its spend is
    the key's spend across all routes, and it applies whether or not the route has a
    cost cap. The result is cached in Redis for 30 s per key.
    """
    cache_key = f"rl:tier:{workspace_id}:{api_key_id}"
    try:
        cached = await redis.get(cache_key)
    except Exception:
        cached = None
    if cached is not None:
        return None if cached == "-" else str(cached)
    tier = await resolve_key_tier(db, workspace_id, api_key_id)
    verdict: str | None = None
    if tier is not None and tier.max_spend_usd is not None:
        spend = await key_period_spend(db, workspace_id, api_key_id, tier.period_type or "monthly")
        if spend >= tier.max_spend_usd:
            verdict = f"budget_tier:{tier.name}"
            log.warning(
                "gateway_budget_tier_exceeded",
                tier_id=str(tier.id),
                api_key_id=str(api_key_id),
                spend=str(spend),
                limit=str(tier.max_spend_usd),
            )
    try:
        await redis.set(cache_key, verdict or "-", ex=_TIER_CACHE_TTL)
    except Exception:
        log.warning("gateway_budget_tier_cache_failed", api_key_id=str(api_key_id))
    return verdict


# ── Runaway holds (review cd:B-09) ────────────────────────────────────────────


async def enforce_runaway_hold(
    db: AsyncSession, workspace_id: uuid.UUID, metadata: dict[str, Any] | None
) -> None:
    """Refuse (429) a request whose run or session the runaway detector holds.

    The run id comes from ``runledger.run_id`` / ``run_id`` metadata and the session
    from ``runledger.session_id`` / ``session_id`` / ``session``, the same keys the
    gateway records runs under. Fails open if Redis and Postgres both fail.
    """
    from runledger_api.core.redis import get_redis  # noqa: PLC0415
    from runledger_api.services.budgets import find_runaway_hold  # noqa: PLC0415

    meta = metadata or {}

    def _first(*keys: str) -> str | None:
        for k in keys:
            value = meta.get(k)
            if isinstance(value, str | int) and str(value).strip():
                return str(value).strip()
        return None

    run_id = _first("runledger.run_id", "run_id")
    session_id = _first("runledger.session_id", "session_id", "session")
    if not run_id and not session_id:
        return
    try:
        held = await find_runaway_hold(
            await get_redis(), db, workspace_id, run_id=run_id, session_id=session_id
        )
    except Exception:
        log.warning("gateway_runaway_hold_check_failed", workspace_id=str(workspace_id))
        return
    if held is None:
        return
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Runaway protection: {held} is on hold",
        headers={"X-Cost-Cap-Reason": "runaway_hold", "Retry-After": "300"},
    )


# Atomic sliding window over a sorted set of request timestamps (ms). Refused requests
# don't take a slot; with consume=0 the call only checks. Returns {allowed, count,
# retry_after_ms}, where retry_after_ms is when the oldest hit leaves the window.
_RPM_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local consume = tonumber(ARGV[4])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = window
  if oldest[2] then retry = tonumber(oldest[2]) + window - now end
  return {0, count, retry}
end
if consume == 1 then
  redis.call('ZADD', key, now, ARGV[5])
  redis.call('PEXPIRE', key, window)
end
return {1, count + consume, 0}
"""
_RPM_WINDOW_MS = 60_000


def rpm_subject(end_user_id: str | None, api_key_id: uuid.UUID | str | None) -> str | None:
    """Who a per-user RPM limit applies to: the end user when the caller names one,
    otherwise the API key, so leaving out X-RunLedger-End-User-Id doesn't bypass the
    limit (review G-14). None only for keyless callers with no end user."""
    if end_user_id:
        return f"user:{end_user_id}"
    if api_key_id:
        return f"key:{api_key_id}"
    return None


async def check_per_user_rpm(
    redis: Any,
    workspace_id: uuid.UUID,
    subject: str,
    route_id: uuid.UUID,
    rpm_limit: int,
    *,
    consume: bool = True,
) -> None:
    """Per-subject, per-route requests-per-minute limit (review G-14).

    A true sliding 60-second window, evaluated atomically in Redis, so concurrent
    requests can't overshoot it. ``consume=False`` checks without taking a slot (used for
    fallback routes, which only count when they serve). Raises 429 with Retry-After (time
    until a slot frees). Fails open, with a warning, if Redis is unavailable.
    """
    key = f"rl:gateway:rpm:{workspace_id}:{route_id}:{subject}"
    now_ms = int(time.time() * 1000)
    try:
        allowed, count, retry_ms = await redis.eval(
            _RPM_SCRIPT,
            1,
            key,
            now_ms,
            _RPM_WINDOW_MS,
            rpm_limit,
            1 if consume else 0,
            f"{now_ms}:{uuid.uuid4().hex[:8]}",
        )
    except Exception:
        # Fail open: if Redis is unavailable, allow the request
        log.warning("gateway_per_user_rpm_redis_error", route_id=str(route_id))
        return
    if int(allowed) == 1:
        return
    log.warning(
        "gateway_per_user_rpm_exceeded",
        subject=subject,
        route_id=str(route_id),
        count=int(count),
        limit=rpm_limit,
    )
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail="Per-user rate limit exceeded for this route",
        headers={"Retry-After": str(max(1, -(-int(retry_ms) // 1000)))},
    )
