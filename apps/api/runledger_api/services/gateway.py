"""
Gateway service: cache key generation, route selection, and request forwarding.

Design
------
* Cache key = SHA-256 of JSON({"model": target_model, "messages": [...]}, sort_keys=True)
  Keyed per workspace so tenants can't share each other's cached responses.
* Routes are sorted by priority ASC (lower = higher priority).
* Forward: httpx async POST to provider base_url/chat/completions.
  Retry once on 429 or 5xx before moving to the next route (fallback).
* Fail open: if all routes fail, raise HTTPException 502.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.gateway import (
    GatewayRequest,
    GatewayRoute,
    GatewayRoutingGroup,
    PromptCache,
)
from runledger_api.services import kafka_export
from runledger_api.services.gateway_hotpath import is_missing, memo_get, memo_put, ttl_cache

log = logging.getLogger(__name__)

# Default prompt cache TTL: 24 hours
_CACHE_TTL_HOURS = 24


def _clone_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(message) for message in messages]


def _normalize_tags(tags: list[str] | None) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for tag in tags or []:
        value = str(tag).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


async def list_routing_groups_for_alias(
    db: AsyncSession,
    workspace_id: Any,
    alias: str,
) -> list[GatewayRoutingGroup]:
    # One lookup per alias per request (review cd:gw-perf).
    memo_key = ("routing_groups", str(workspace_id), alias)
    cached = memo_get(memo_key)
    if not is_missing(cached):
        return list(cached)
    stmt = (
        select(GatewayRoutingGroup)
        .where(
            GatewayRoutingGroup.workspace_id == workspace_id,
            GatewayRoutingGroup.alias == alias,
            GatewayRoutingGroup.is_active.is_(True),
        )
        .order_by(GatewayRoutingGroup.created_at.asc(), GatewayRoutingGroup.id.asc())
    )
    result = await db.execute(stmt)
    groups = list(result.scalars().all())
    memo_put(memo_key, groups)
    return list(groups)


async def resolve_request_tags(
    db: AsyncSession,
    workspace_id: Any,
    alias: str,
    request_tags: list[str] | None = None,
) -> list[str]:
    normalized = _normalize_tags(request_tags)
    if normalized:
        return normalized
    groups = await list_routing_groups_for_alias(db, workspace_id, alias)
    default_tags: list[str] = []
    for group in groups:
        default_tags.extend(group.default_tags or [])
    return _normalize_tags(default_tags)


def _matching_group_ids(
    groups: list[GatewayRoutingGroup],
    request_tags: list[str] | None,
) -> set[Any]:
    positive_tags = {tag for tag in _normalize_tags(request_tags) if not tag.startswith("!")}
    if not positive_tags:
        return set()
    matching: set[Any] = set()
    for group in groups:
        required = {tag for tag in (group.match_tags or []) if tag}
        if required and required.issubset(positive_tags):
            matching.add(group.id)
    return matching


def make_cache_key(
    target_model: str,
    messages: list[dict[str, Any]],
    params: dict[str, Any] | None = None,
) -> str:
    """64-char hex SHA-256 of the model, messages and every output-affecting parameter
    (tools, tool_choice, response_format, temperature, seed, max_tokens, …; review G-07).
    """
    payload = json.dumps(
        {"model": target_model, "messages": messages, "params": params or {}},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _route_timeout_ms(route: GatewayRoute, *, stream: bool) -> int | None:
    cfg = route.config or {}
    key = "stream_timeout_ms" if stream else "completion_timeout_ms"
    value = cfg.get(key) if isinstance(cfg, dict) else None
    if value is not None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return route.timeout_ms
    return route.timeout_ms


def _classify_fallback_triggers(exc: Exception) -> set[str]:
    triggers: set[str] = set()
    if isinstance(exc, httpx.TimeoutException):
        triggers.add("timeout")
    if isinstance(exc, httpx.HTTPStatusError):
        status_code = exc.response.status_code
        body_text = ""
        try:
            body_text = exc.response.text.lower()
        except Exception:  # noqa: BLE001
            body_text = ""
        if status_code in {400, 403} and any(
            token in body_text
            for token in ("content policy", "content_filter", "safety", "moderation", "policy")
        ):
            triggers.add("content_policy")
        if status_code in {400, 413} and any(
            token in body_text
            for token in (
                "context",
                "maximum context",
                "context length",
                "too many tokens",
                "prompt too long",
            )
        ):
            triggers.add("context_window")
    return triggers


def _apply_prompt_overrides(
    messages: list[dict[str, Any]],
    overrides: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not overrides:
        return messages
    patched = _clone_messages(messages)
    system_message = overrides.get("system_message")
    if isinstance(system_message, str) and system_message.strip():
        patched.insert(0, {"role": "system", "content": system_message.strip()})
    prompt_prefix = overrides.get("prompt_prefix")
    prompt_suffix = overrides.get("prompt_suffix")
    for message in reversed(patched):
        if message.get("role") == "user" and isinstance(message.get("content"), str):
            content = str(message["content"])
            if isinstance(prompt_prefix, str) and prompt_prefix:
                content = f"{prompt_prefix}\n{content}"
            if isinstance(prompt_suffix, str) and prompt_suffix:
                content = f"{content}\n{prompt_suffix}"
            message["content"] = content
            break
    return patched


def _override_value(base: Any, overrides: dict[str, Any] | None, key: str) -> Any:
    if overrides and key in overrides:
        return overrides[key]
    return base


def _response_text(response_json: dict[str, Any]) -> str:
    choices = response_json.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    return content if isinstance(content, str) else ""


def _shadow_similarity(primary_text: str, mirror_text: str) -> float:
    if not primary_text and not mirror_text:
        return 1.0
    primary_tokens = set(primary_text.lower().split())
    mirror_tokens = set(mirror_text.lower().split())
    if not primary_tokens and not mirror_tokens:
        return 1.0
    union = primary_tokens.union(mirror_tokens)
    if not union:
        return 0.0
    return len(primary_tokens.intersection(mirror_tokens)) / len(union)


# The exact-cache mirror gateway-rs reads (Wave 5.5): one Redis string per live entry,
# ``rl:gateway:xcache:<workspace>:<cache key>`` → {"id", "model", "response",
# "prompt_tokens", "completion_tokens"}, expiring with the entry. Postgres stays the
# record (hit counts, eviction, the stats card); the mirror only answers lookups, so
# gateway-rs serves a hit without a Python hop. Every write is best effort: a missing
# mirror entry is a miss for gateway-rs, never a wrong answer.
XCACHE_PREFIX = "rl:gateway:xcache"


def xcache_key(workspace_id: Any, cache_key: str) -> str:
    return f"{XCACHE_PREFIX}:{workspace_id}:{cache_key}"


async def mirror_cache_entry(entry: PromptCache, *, only_if_absent: bool = False) -> None:
    """Copy a live cache entry to the Redis mirror, expiring with it."""
    from runledger_api.core.redis import get_redis  # noqa: PLC0415

    ttl = None
    if entry.expires_at is not None:
        ttl = int((entry.expires_at - datetime.now(UTC)).total_seconds())
        if ttl <= 0:
            return
    value = json.dumps(
        {
            "id": str(entry.id),
            "model": entry.model,
            "response": entry.response_json,
            "prompt_tokens": entry.prompt_tokens,
            "completion_tokens": entry.completion_tokens,
        },
        default=str,
    )
    try:
        redis = await get_redis()
        await redis.set(
            xcache_key(entry.workspace_id, entry.cache_key), value, ex=ttl, nx=only_if_absent
        )
    except Exception:  # noqa: BLE001 — the mirror is an accelerator, never required
        log.warning("gateway_xcache_mirror_failed", extra={"workspace_id": str(entry.workspace_id)})


async def unmirror_cache_keys(workspace_id: Any, cache_keys: list[str]) -> None:
    """Drop evicted entries from the Redis mirror."""
    if not cache_keys:
        return
    from runledger_api.core.redis import get_redis  # noqa: PLC0415

    try:
        redis = await get_redis()
        await redis.delete(*[xcache_key(workspace_id, k) for k in cache_keys])
    except Exception:  # noqa: BLE001
        log.warning("gateway_xcache_unmirror_failed", extra={"workspace_id": str(workspace_id)})


async def check_cache(
    db: AsyncSession,
    workspace_id: Any,
    cache_key: str,
    *,
    model: str | None = None,
) -> PromptCache | None:
    """Return a live (not-expired) cache entry when the workspace's cache profile
    allows it for ``model`` (review G-09: one profile, its fields enforced)."""
    from runledger_api.services.gateway_cache import get_cache_profile  # noqa: PLC0415

    profile = await get_cache_profile(db, workspace_id)
    if not profile.allows(model):
        return None
    entry = await _live_cache_entry(db, workspace_id, cache_key)
    if entry is not None:
        # Entries stored before the mirror existed (or after a Redis restart) are copied
        # on their first Python hit, so gateway-rs serves the next one.
        await mirror_cache_entry(entry, only_if_absent=True)
    return entry


async def _live_cache_entry(
    db: AsyncSession, workspace_id: Any, cache_key: str
) -> PromptCache | None:
    now = datetime.now(UTC)
    stmt = select(PromptCache).where(
        PromptCache.workspace_id == workspace_id,
        PromptCache.cache_key == cache_key,
        (PromptCache.expires_at.is_(None)) | (PromptCache.expires_at > now),
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def increment_hit_count(
    db: AsyncSession, cache_entry: PromptCache, *, commit: bool = True
) -> None:
    """Bump hit_count without fetching the row again. ``commit=False`` leaves it in the
    caller's transaction (a cache hit records everything in one commit, W5-0)."""
    await db.execute(
        update(PromptCache)
        .where(PromptCache.id == cache_entry.id)
        .values(hit_count=PromptCache.hit_count + 1)
    )
    if commit:
        await db.commit()


async def store_cache(
    db: AsyncSession,
    workspace_id: Any,
    cache_key: str,
    model: str,
    response_json: dict[str, Any],
    prompt_tokens: int | None,
    completion_tokens: int | None,
    *,
    scope_model: str | None = None,
) -> None:
    """Insert a prompt cache entry (skip if the key already exists or the workspace's
    cache profile excludes this model). The profile's TTL sets the expiry and its
    ``max_entries`` / ``eviction_policy`` bound the cache (review G-09)."""
    from runledger_api.services.gateway_cache import (  # noqa: PLC0415
        enforce_max_entries,
        get_cache_profile,
    )

    profile = await get_cache_profile(db, workspace_id)
    if not profile.allows(scope_model or model):
        return
    existing = await _live_cache_entry(db, workspace_id, cache_key)
    if existing:
        return  # already cached by a concurrent request

    ttl = profile.ttl_seconds or (_CACHE_TTL_HOURS * 3600)
    expires_at = datetime.now(UTC) + timedelta(seconds=int(ttl))
    entry = PromptCache(
        workspace_id=workspace_id,
        cache_key=cache_key,
        model=model,
        response_json=response_json,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        hit_count=0,
        expires_at=expires_at,
    )
    db.add(entry)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        return
    await mirror_cache_entry(entry)
    await enforce_max_entries(db, workspace_id, profile)


async def select_routes(
    db: AsyncSession,
    workspace_id: Any,
    alias: str,
    request_tags: list[str] | None = None,
    preferred_region: str | None = None,
) -> list[GatewayRoute]:
    """Return active routes for alias ordered by priority ASC.

    The route rows are loaded once per alias per request (request memo); the tag,
    group and region filters below are pure, so every caller still gets its own view.
    """
    groups = await list_routing_groups_for_alias(db, workspace_id, alias)
    matched_group_ids = _matching_group_ids(groups, request_tags)
    memo_key = ("routes", str(workspace_id), alias)
    cached = memo_get(memo_key)
    if is_missing(cached):
        stmt = (
            select(GatewayRoute)
            .where(
                GatewayRoute.workspace_id == workspace_id,
                GatewayRoute.alias == alias,
                GatewayRoute.is_active.is_(True),
            )
            # Deterministic ties, so the Rust decision engine (W5-B) picks the same route.
            .order_by(
                GatewayRoute.priority.asc(), GatewayRoute.created_at.asc(), GatewayRoute.id.asc()
            )
        )
        result = await db.execute(stmt)
        cached = list(result.scalars().all())
        memo_put(memo_key, cached)
    routes = list(cached)
    if matched_group_ids:
        routes = [route for route in routes if route.routing_group_id in matched_group_ids]
    filtered = routes
    if request_tags:
        tag_set = set(request_tags)
        filtered = []
        for route in routes:
            required = set(route.required_tags or [])
            excluded = set(route.excluded_tags or [])
            dynamic_excluded = {tag[1:] for tag in tag_set if tag.startswith("!")}
            if required and not required.issubset(
                {tag for tag in tag_set if not tag.startswith("!")}
            ):
                continue
            if excluded and (
                excluded.intersection(tag_set) or excluded.intersection(dynamic_excluded)
            ):
                continue
            filtered.append(route)
    if preferred_region:
        region_matches = [
            route for route in filtered if (route.region or "").lower() == preferred_region.lower()
        ]
        if region_matches:
            remainder = [route for route in filtered if route not in region_matches]
            return region_matches + remainder
    return filtered


async def _rank_routes_by_region_latency(
    db: AsyncSession,
    workspace_id: Any,
    routes: list[GatewayRoute],
) -> list[GatewayRoute]:
    region_routes = [route for route in routes if route.region]
    if len(region_routes) < 2:
        return routes
    # A 24 h aggregate: reuse it for a few seconds instead of per request (cd:gw-perf).
    cache_key = (
        "region_latency",
        str(workspace_id),
        tuple(sorted(str(r.id) for r in region_routes)),
    )
    cached_map = ttl_cache.get(cache_key)
    if not is_missing(cached_map):
        latency_map = dict(cached_map)
        return _sort_by_region_latency(routes, latency_map)
    rows = await db.execute(
        select(
            GatewayRoute.region,
            func.avg(GatewayRequest.latency_ms).label("avg_latency"),
        )
        .select_from(GatewayRequest)
        .join(GatewayRoute, GatewayRequest.route_id == GatewayRoute.id)
        .where(
            GatewayRequest.workspace_id == workspace_id,
            GatewayRoute.id.in_([route.id for route in region_routes]),
            GatewayRequest.latency_ms.is_not(None),
            GatewayRequest.created_at >= datetime.now(UTC) - timedelta(hours=24),
        )
        .group_by(GatewayRoute.region)
    )
    latency_map = {
        str(row.region).lower(): float(row.avg_latency)
        for row in rows.all()
        if row.region and row.avg_latency is not None
    }
    ttl_cache.put(cache_key, latency_map)
    return _sort_by_region_latency(routes, latency_map)


def _sort_by_region_latency(
    routes: list[GatewayRoute], latency_map: dict[str, float]
) -> list[GatewayRoute]:
    if not latency_map:
        return routes
    return sorted(
        routes,
        key=lambda route: (
            latency_map.get((route.region or "").lower(), float("inf")),
            route.priority,
        ),
    )


ROUND_ROBIN_KEY = "rl:gateway:rr:{workspace}:{group}"
ROUND_ROBIN_TTL_S = 30 * 24 * 3600


async def _round_robin_pick(
    workspace_id: Any,
    group_id: Any,
    routes: list[GatewayRoute],
    *,
    turns: dict[str, int] | None = None,
    advance: bool = True,
) -> tuple[GatewayRoute, str]:
    """Next route of a round-robin group: a Redis counter per group, shared by every API
    replica, walks the group's routes in a fixed order (priority, then id). Returns the
    route and the turn label (``2/3``). Without Redis it picks at random and says so.

    The counter advances once per request that reaches this group, whichever of its
    routes are eligible for that request (tags, region, health), so rotation is exact
    when every route is eligible and still spreads load when some are filtered out.

    ``turns`` is the request's memo: the preflight chooses the primary route and then
    the route of each fallback step, so a second pick for the same group in one request
    reuses the turn it already took. ``advance=False`` (the test-request dry run) peeks
    at the next turn without taking it.
    """
    from runledger_api.core.redis import redis_client  # noqa: PLC0415

    ordered = sorted(routes, key=lambda r: (r.priority, str(r.id)))
    key = ROUND_ROBIN_KEY.format(workspace=workspace_id, group=group_id)
    memo_key = str(group_id)
    try:
        if turns is not None and memo_key in turns:
            turn = turns[memo_key]
        elif not advance:
            turn = int(await redis_client.get(key) or 0) + 1
        else:
            turn = int(await redis_client.incr(key))
            if turn == 1:
                await redis_client.expire(key, ROUND_ROBIN_TTL_S)
        if turns is not None:
            turns[memo_key] = turn
    except Exception:  # noqa: BLE001 - never fail a request over the rotation counter
        log.warning("gateway_round_robin_counter_unavailable group=%s", group_id)
        return random.choice(ordered), "random(redis_unavailable)"
    index = (turn - 1) % len(ordered)
    return ordered[index], f"{index + 1}/{len(ordered)}"


async def choose_route_for_alias(
    db: AsyncSession,
    workspace_id: Any,
    alias: str,
    messages: list[dict[str, Any]],
    request_tags: list[str] | None = None,
    preferred_region: str | None = None,
    *,
    rotation_turns: dict[str, int] | None = None,
    advance_rotation: bool = True,
) -> tuple[GatewayRoute | None, str]:
    """
    Return the best route and decision reason for an alias.

    ``rotation_turns`` and ``advance_rotation`` are passed to round-robin groups (see
    ``_round_robin_pick``).

    Uses the routing policy engine when available, then filters the result through
    tag/region/active state checks. Falls back to plain route ordering if a policy
    candidate is unavailable after filtering.
    """
    from runledger_api.services.routing import select_route_with_policy  # noqa: PLC0415

    filtered = await select_routes(
        db,
        workspace_id,
        alias,
        request_tags=request_tags,
        preferred_region=preferred_region,
    )
    if not filtered:
        return None, "no-routes"

    groups = await list_routing_groups_for_alias(db, workspace_id, alias)
    group_map = {group.id: group for group in groups}
    top_group = group_map.get(filtered[0].routing_group_id) if filtered else None
    latency_region_ranked = await _rank_routes_by_region_latency(db, workspace_id, filtered)
    if preferred_region:
        preferred_matches = [
            route for route in filtered if (route.region or "").lower() == preferred_region.lower()
        ]
        if not preferred_matches and latency_region_ranked:
            fallback_route = latency_region_ranked[0]
            return fallback_route, (
                f"cross_region_fallback:{preferred_region}->{fallback_route.region or 'default'}|priority"
            )
    elif (
        latency_region_ranked
        and latency_region_ranked[0].region
        and latency_region_ranked != filtered
    ):
        filtered = latency_region_ranked
    if top_group and top_group.strategy_type == "latency_optimized":
        route_ids = [route.id for route in filtered if route.routing_group_id == top_group.id]
        stats_key = ("group_latency", str(workspace_id), tuple(sorted(str(r) for r in route_ids)))
        cached_stats = ttl_cache.get(stats_key) if route_ids else None
        if route_ids and not is_missing(cached_stats):
            latency_map = {uuid_key: v for uuid_key, v in cached_stats.items()}
            ranked = sorted(
                [route for route in filtered if route.id in latency_map],
                key=lambda route: (latency_map[route.id], route.priority),
            )
            if ranked:
                return ranked[0], f"routing_group:{top_group.name}|latency_optimized"
        elif route_ids:
            stats_stmt = (
                select(
                    GatewayRequest.route_id,
                    func.avg(GatewayRequest.latency_ms).label("avg_latency"),
                )
                .where(
                    GatewayRequest.workspace_id == workspace_id,
                    GatewayRequest.route_id.in_(route_ids),
                    GatewayRequest.latency_ms.is_not(None),
                )
                .group_by(GatewayRequest.route_id)
            )
            stats_result = await db.execute(stats_stmt)
            latency_map = {
                row.route_id: float(row.avg_latency)
                for row in stats_result.all()
                if row.avg_latency is not None
            }
            ttl_cache.put(stats_key, latency_map)
            if latency_map:
                ranked = sorted(
                    [route for route in filtered if route.id in latency_map],
                    key=lambda route: (latency_map[route.id], route.priority),
                )
                if ranked:
                    return ranked[0], f"routing_group:{top_group.name}|latency_optimized"
    if top_group and top_group.strategy_type == "round_robin":
        group_routes = [route for route in filtered if route.routing_group_id == top_group.id]
        if group_routes:
            selected, turn = await _round_robin_pick(
                workspace_id,
                top_group.id,
                group_routes,
                turns=rotation_turns,
                advance=advance_rotation,
            )
            return selected, f"routing_group:{top_group.name}|round_robin:{turn}"

    try:
        policy_route, decision_reason = await select_route_with_policy(
            db,
            workspace_id,
            alias,
            messages,
        )
        if any(route.id == policy_route.id for route in filtered):
            return policy_route, decision_reason
        if policy_route.alias != alias:
            # budget_aware / complexity_based switch to another alias on purpose; accept
            # the route if it passes the same tag/region/active checks under its own
            # alias instead of discarding the decision (review G-02).
            switched = await select_routes(
                db,
                workspace_id,
                policy_route.alias,
                request_tags=request_tags,
                preferred_region=preferred_region,
            )
            if any(route.id == policy_route.id for route in switched):
                return policy_route, decision_reason
    except Exception:  # noqa: BLE001
        log.exception("gateway_policy_selection_failed alias=%s", alias)

    fallback = filtered[0]
    reason = "priority"
    if top_group:
        reason = f"routing_group:{top_group.name}|{top_group.strategy_type}|{reason}"
    if preferred_region and fallback.region and fallback.region.lower() == preferred_region.lower():
        reason = f"region_preferred:{preferred_region}|priority"
    return fallback, reason


def _build_payload(
    route: GatewayRoute,
    messages: list[dict[str, Any]],
    temperature: float | None,
    max_tokens: int | None,
    top_p: float | None = None,
    frequency_penalty: float | None = None,
    presence_penalty: float | None = None,
    seed: int | None = None,
    stop: str | list[str] | None = None,
    response_format: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    stream: bool = False,
) -> dict[str, Any]:
    """Build the provider-bound JSON payload, omitting None fields."""
    payload: dict[str, Any] = {
        "model": route.target_model,
        "messages": messages,
    }
    optional = {
        "temperature": temperature,
        "max_tokens": max_tokens,
        "top_p": top_p,
        "frequency_penalty": frequency_penalty,
        "presence_penalty": presence_penalty,
        "seed": seed,
        "stop": stop,
        "response_format": response_format,
        "tools": tools,
        "tool_choice": tool_choice,
    }
    for k, v in optional.items():
        if v is not None:
            payload[k] = v
    if stream:
        payload["stream"] = True
    return payload


async def forward_request(
    route: GatewayRoute,
    messages: list[dict[str, Any]],
    temperature: float | None,
    max_tokens: int | None,
    top_p: float | None = None,
    frequency_penalty: float | None = None,
    presence_penalty: float | None = None,
    seed: int | None = None,
    stop: str | list[str] | None = None,
    response_format: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    reasoning_effort: str | None = None,
    timeout_override_ms: int | None = None,
) -> dict[str, Any]:
    """
    Forward the completion request to the provider (non-streaming).

    ``timeout_override_ms`` replaces the route's completion timeout for this call only
    (never written onto the route; review G-20).

    Returns the raw provider JSON response dict.
    Raises httpx.HTTPStatusError on 4xx/5xx from the provider.
    Dispatches to the appropriate provider adapter based on route.provider.
    """
    from runledger_api.services.gateway_providers import (
        get_adapter,  # noqa: PLC0415
        timeout_override,  # noqa: PLC0415
    )

    adapter = get_adapter(route.provider)
    with timeout_override(stream=False, timeout_ms=timeout_override_ms):
        return await adapter.forward(
            route,
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            top_p=top_p,
            frequency_penalty=frequency_penalty,
            presence_penalty=presence_penalty,
            seed=seed,
            stop=stop,
            response_format=response_format,
            tools=tools,
            tool_choice=tool_choice,
            reasoning_effort=reasoning_effort,
        )


async def stream_request(
    route: GatewayRoute,
    messages: list[dict[str, Any]],
    temperature: float | None,
    max_tokens: int | None,
    top_p: float | None = None,
    frequency_penalty: float | None = None,
    presence_penalty: float | None = None,
    seed: int | None = None,
    stop: str | list[str] | None = None,
    response_format: dict[str, Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    reasoning_effort: str | None = None,
    timeout_override_ms: int | None = None,
) -> AsyncGenerator[bytes]:
    """
    Stream SSE chunks from the provider, yielding raw bytes lines.

    Yields each b"data: ..." line verbatim so the caller can stream them
    directly to the client as a Server-Sent Events response.
    Dispatches to the appropriate provider adapter based on route.provider.
    """
    from runledger_api.services.gateway_providers import (
        get_adapter,  # noqa: PLC0415
        timeout_override,  # noqa: PLC0415
    )

    adapter = get_adapter(route.provider)
    chunks = adapter.stream(
        route,
        messages,
        temperature=temperature,
        max_tokens=max_tokens,
        top_p=top_p,
        frequency_penalty=frequency_penalty,
        presence_penalty=presence_penalty,
        seed=seed,
        stop=stop,
        response_format=response_format,
        tools=tools,
        tool_choice=tool_choice,
        reasoning_effort=reasoning_effort,
    ).__aiter__()
    # The override is set and reset around each step, never held across a ``yield``: a
    # consumer may resume this generator from another context (provider-execute reads
    # the first chunk in the endpoint, StreamingResponse the rest in its own task), and
    # resetting a ContextVar token there raised after [DONE] and dropped the connection
    # (W5-0, spike #5).
    try:
        while True:
            with timeout_override(stream=True, timeout_ms=timeout_override_ms):
                try:
                    chunk = await chunks.__anext__()
                except StopAsyncIteration:
                    break
            yield chunk
    finally:
        aclose = getattr(chunks, "aclose", None)
        if aclose is not None:
            await aclose()


_HEADROOM_STATUSES = frozenset({"applied", "skipped", "failed_open"})


def headroom_columns(headroom: dict[str, Any] | None) -> dict[str, Any]:
    """``gateway_requests`` headroom_* values from a decision's ``headroom`` object."""
    if not isinstance(headroom, dict) or headroom.get("status") not in _HEADROOM_STATUSES:
        return {}

    def _int(key: str) -> int | None:
        value = headroom.get(key)
        try:
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    cost = headroom.get("cost_saved_usd")
    try:
        cost_dec = Decimal(str(cost)) if cost is not None else None
    except (ArithmeticError, ValueError):
        cost_dec = None
    reason = headroom.get("reason")
    mode = headroom.get("mode")
    return {
        "headroom_status": headroom["status"],
        "headroom_reason": str(reason)[:1000] if reason else None,
        "headroom_mode": str(mode)[:16] if mode else None,
        "headroom_tokens_before": _int("tokens_before"),
        "headroom_tokens_after": _int("tokens_after"),
        "headroom_tokens_saved": _int("tokens_saved"),
        "headroom_cost_saved_usd": cost_dec,
    }


async def record_gateway_request(
    db: AsyncSession,
    workspace_id: Any,
    model_requested: str,
    route: GatewayRoute | None,
    model_used: str | None,
    cache_hit: bool,
    input_tokens: int | None,
    output_tokens: int | None,
    latency_ms: int | None,
    req_status: str,
    decision_reason: str | None = None,
    config_fingerprint: dict[str, Any] | None = None,
    segment_key: str | None = None,
    *,
    request_id: Any = None,
    run_id: Any = None,
    api_key_id: Any = None,
    workflow: str | None = None,
    headroom: dict[str, Any] | None = None,
    commit: bool = True,
    count_route_usage: bool = True,
) -> GatewayRequest:
    """Insert (or, for a known ``request_id``, complete) a GatewayRequest log entry.

    ``commit=False`` leaves the row in the caller's transaction; the caller then commits
    with ``commit_with_route_usage`` so the cost-cap counters get its tokens.
    ``count_route_usage=False`` when gateway-rs already added them on the request path
    (the async write path, W5-D).

    ``request_id`` is the id preflight minted and the gateway echoes on finalize; a
    streamed call's runtime event may have created the row first, so it is updated in
    place instead of logged twice. ``run_id`` / ``api_key_id`` / ``workflow`` persist
    the attribution (review G-19, O-12)."""
    values: dict[str, Any] = {
        "workspace_id": workspace_id,
        "route_id": route.id if route else None,
        "model_requested": model_requested,
        "model_used": model_used,
        "cache_hit": cache_hit,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency_ms": latency_ms,
        "status": req_status,
        "decision_reason": decision_reason,
        "config_fingerprint": config_fingerprint,
        "segment_key": segment_key,
        "run_id": run_id,
        "api_key_id": api_key_id,
        "workflow": workflow[:255] if workflow else None,
        **headroom_columns(headroom),
    }
    existing = await db.get(GatewayRequest, request_id) if request_id is not None else None
    prior_in = prior_out = 0
    if existing is not None and existing.workspace_id == workspace_id:
        prior_in, prior_out = int(existing.input_tokens or 0), int(existing.output_tokens or 0)
        for field, value in values.items():
            if value is not None or field in {"decision_reason"}:
                setattr(existing, field, value)
        entry = existing
    else:
        entry = GatewayRequest(**values)
        if request_id is not None and existing is None:
            entry.id = request_id
        db.add(entry)
    await db.flush()
    # Route cost-cap counters get only the tokens this call added (review cd:gw-perf),
    # once the row is committed (Wave 3.5 item 13: exact seeding).
    from runledger_api.services.gateway_controls import (  # noqa: PLC0415
        commit_with_route_usage,
        queue_route_usage,
    )

    if count_route_usage:
        queue_route_usage(
            db,
            workspace_id,
            entry.route_id,
            int(entry.input_tokens or 0) - prior_in,
            int(entry.output_tokens or 0) - prior_out,
            status=entry.status,
        )
    kafka_event_type = (
        "gateway.request.completed"
        if req_status in {"success", "cache_hit"}
        else "gateway.request.rejected"
    )
    try:
        await kafka_export.publish_event(
            db,
            workspace_id=workspace_id,
            event_type=kafka_event_type,
            payload={
                "run_id": str(entry.id),
                "gateway_request_id": str(entry.id),
                "route_id": str(route.id) if route else None,
                "model_requested": model_requested,
                "model_used": model_used,
                "cache_hit": cache_hit,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "latency_ms": latency_ms,
                "status": req_status,
                "decision_reason": decision_reason,
                "agent_run_id": str(run_id) if run_id else None,
                "api_key_id": str(api_key_id) if api_key_id else None,
                "workflow": workflow,
                "source": "runledger.gateway",
                "event_summary": f"Gateway request {req_status}",
                "idempotency_key": f"gateway-request:{entry.id}:{req_status}",
            },
        )
        if route is not None and (
            route.target_model != model_requested
            or route.alias != model_requested
            or (decision_reason and "fallback" in decision_reason)
        ):
            await kafka_export.publish_event(
                db,
                workspace_id=workspace_id,
                event_type="route.changed",
                payload={
                    "run_id": str(entry.id),
                    "gateway_request_id": str(entry.id),
                    "route_id": str(route.id),
                    "requested_alias": model_requested,
                    "selected_alias": route.alias,
                    "selected_model": route.target_model,
                    "decision_reason": decision_reason,
                    "source": "runledger.gateway",
                    "event_summary": "Gateway route changed",
                    "idempotency_key": f"route-changed:{entry.id}:{route.id}",
                },
            )
    except Exception:
        log.exception("kafka_export.gateway_request_failed gateway_request_id=%s", str(entry.id))
    if commit:
        await commit_with_route_usage(db)
    return entry
