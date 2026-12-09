"""
Gateway rule snapshot: build, sign, publish, invalidate (W5-A).

The gateway preflight decides every request from rules that live in Postgres. Wave 5
moves that decision into gateway-rs without creating a second policy system: rules
are still created, edited, validated and audited only here, and gateway-rs receives a
read-only, versioned, signed copy per workspace.

* **Build** (:func:`build_snapshot_body`): one document per workspace with everything
  the preflight decides from (schema: ``schemas/gateway_snapshot.py``). Whatever a
  consumer cannot decide from the document alone is listed in ``requires_python``.
* **Version**: a counter per workspace in ``gateway_rule_snapshots``, bumped by one
  only when the canonical body changes, under a per-workspace advisory lock, so it is
  monotonic and two publishers can't race an older body over a newer one.
* **Sign**: HMAC-SHA256 with the gateway signing secret, the key gateway-rs already
  signs its runtime events with (no new secret).
* **Publish**: a Redis hash per workspace plus a pub/sub invalidation message, written
  by one Lua script that refuses to go back to an older version.
* **Invalidate**: the trigger is the audit log. Every audited config change adds an
  ``AuditEvent`` to the session; :func:`_before_flush` notes the workspaces whose
  snapshot it touches (:data:`SNAPSHOT_SOURCES`) and :func:`_after_commit` publishes
  them once the change is committed (target: ≤ 1 s). A missed publish (a worker that
  exits right after committing, Redis down) is caught by :func:`reconcile_once`, which
  the API runs on start and every ``GATEWAY_SNAPSHOT_RECONCILE_SECONDS``.

Counter state (budget spend, rate-limit windows, route cooldowns, runaway holds) is
not in the snapshot: it changes per request and stays in Redis / Postgres.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import event as sa_event
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from runledger_api.core.config import settings
from runledger_api.models.access_groups import AccessGroup, AccessGroupMember
from runledger_api.models.agents import Agent
from runledger_api.models.audit import AuditEvent
from runledger_api.models.budget_overrides import BudgetOverride
from runledger_api.models.budget_tiers import BudgetTier
from runledger_api.models.budgets import Budget
from runledger_api.models.cache_config import ResponseCacheConfig
from runledger_api.models.gateway import GatewayRoute, GatewayRoutingGroup, RoutingPolicy
from runledger_api.models.gateway_snapshot import GatewayRuleSnapshot
from runledger_api.models.guardrails import GuardrailRule, PartnerGuardrail
from runledger_api.models.metering import ProviderPricing
from runledger_api.models.security import IpAclRule, WorkspaceSecuritySettings
from runledger_api.models.tags import AutoTaggingRule
from runledger_api.models.tenant import ApiKey, Tenant, User, Workspace
from runledger_api.models.tool_policies import ToolPolicy
from runledger_api.schemas.gateway_snapshot import (
    SCHEMA_NAME,
    SCHEMA_VERSION,
    GatewayRuleSnapshotBody,
)
from runledger_api.services.partner_guardrails import ENFORCED_PROVIDERS

log = structlog.get_logger()

REDIS_PREFIX = "runledger:gw:snapshot:"
INVALIDATE_CHANNEL = "runledger:gw:snapshot:invalidate"
# key_hash → workspace_id for every active key in a published snapshot, so a consumer
# can find the workspace of a bearer token without asking the API.
KEY_INDEX = f"{REDIS_PREFIX}keys"
_RECONCILE_LOCK = f"{REDIS_PREFIX}reconcile-lock"


def redis_key(workspace_id: uuid.UUID | str) -> str:
    return f"{REDIS_PREFIX}{workspace_id}"


def _key_set(workspace_id: uuid.UUID | str) -> str:
    return f"{REDIS_PREFIX}{workspace_id}:keyhashes"


# ── What feeds the snapshot (the invalidation contract) ──────────────────────


@dataclass(frozen=True)
class SnapshotSource:
    """One snapshot section: the models it reads and the audit actions that change them.

    ``tests/test_gateway_snapshot.py`` enumerates these: every body section has a
    source, every action prefix is one the code really emits, and every router that
    writes one of these models emits a matching audit action. A missed hook would
    leave gateway-rs deciding from stale rules, so it is a test failure."""

    section: str
    models: tuple[type, ...]
    actions: tuple[str, ...]  # exact actions, or prefixes ending in "."/"_"


SNAPSHOT_SOURCES: tuple[SnapshotSource, ...] = (
    # The org's status gates every key (a suspended org is refused); the decision engine
    # switch (W5-B) is a workspace setting.
    SnapshotSource(
        "workspace",
        (Workspace, Tenant),
        (
            "workspace.status_changed",
            "workspace.deleted",
            "org.lifecycle_updated",
            "gateway_engine.updated",
        ),
    ),
    SnapshotSource("api_keys", (ApiKey,), ("api_key.",)),
    SnapshotSource("ip_acl", (IpAclRule,), ("ip_acl.",)),
    SnapshotSource("access_groups", (AccessGroup, AccessGroupMember), ("access_group.",)),
    SnapshotSource(
        "required_metadata", (WorkspaceSecuritySettings,), ("security.settings_updated",)
    ),
    SnapshotSource("budget_tiers", (BudgetTier,), ("budget_tier.",)),
    SnapshotSource("budgets", (Budget,), ("budget.",)),
    SnapshotSource("budget_overrides", (BudgetOverride,), ("budget_override.",)),
    SnapshotSource("routing_groups", (GatewayRoutingGroup,), ("gateway_routing_group.",)),
    # Flywheel recommendations apply / roll back route and policy changes.
    # Routes carry their price and provider profile (pricing rows, global or per workspace).
    SnapshotSource(
        "routes",
        (GatewayRoute, ProviderPricing),
        ("gateway_route.", "flywheel.recommendation_", "pricing."),
    ),
    SnapshotSource("routing_policies", (RoutingPolicy,), ("gateway_policy.",)),
    SnapshotSource("guardrails", (GuardrailRule, PartnerGuardrail), ("guardrail.",)),
    SnapshotSource("auto_tag_rules", (AutoTaggingRule,), ("auto_tag_rule.",)),
    SnapshotSource("agents", (Agent,), ("agent.",)),
    # The tool registry stores a tool's policy as a managed ToolPolicy row.
    SnapshotSource("tool_policies", (ToolPolicy,), ("tool_policy.", "tool_registry.")),
    SnapshotSource("cache_profile", (ResponseCacheConfig,), ("response_cache.",)),
)

# Audit actions under a covered prefix that change nothing the snapshot holds.
IGNORED_ACTIONS = frozenset(
    {
        "guardrail.feedback",  # false-positive feedback on an event, not a rule
        "api_key.used",
        "gateway_snapshot.rebuilt",  # the operator's own rebuild (would loop)
    }
)

# Body sections derived from code or deployment config, not from audited rows.
DERIVED_SECTIONS = frozenset(
    {"schema", "schema_name", "schema_version", "deployment", "pii_redaction", "requires_python"}
)


def is_snapshot_action(action: str | None) -> bool:
    if not action or action in IGNORED_ACTIONS:
        return False
    for source in SNAPSHOT_SOURCES:
        for pattern in source.actions:
            if pattern.endswith((".", "_")):
                if action.startswith(pattern):
                    return True
            elif action == pattern:
                return True
    return False


# ── Canonical form and signature ─────────────────────────────────────────────


def canonical_json(value: Any) -> str:
    """The exact text that is hashed and signed: sorted keys, no whitespace, UTF-8."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(body_text: str) -> str:
    return hashlib.sha256(body_text.encode("utf-8")).hexdigest()


def signing_payload(workspace_id: str, version: int, built_at: str, body_text: str) -> bytes:
    return f"{workspace_id}.{version}.{built_at}.".encode() + body_text.encode("utf-8")


def sign(workspace_id: str, version: int, built_at: str, body_text: str) -> str:
    return hmac.new(
        settings.effective_ingest_signing_secret.encode(),
        signing_payload(workspace_id, version, built_at, body_text),
        hashlib.sha256,
    ).hexdigest()


def verify(envelope: dict[str, Any]) -> bool:
    """True when ``envelope`` (Redis hash or internal endpoint) carries a valid signature."""
    try:
        expected = sign(
            str(envelope["workspace_id"]),
            int(envelope["version"]),
            str(envelope["built_at"]),
            str(envelope["body"]),
        )
    except (KeyError, TypeError, ValueError):
        return False
    return hmac.compare_digest(expected, str(envelope.get("signature") or ""))


# ── Build ────────────────────────────────────────────────────────────────────


def _s(value: Any) -> str | None:
    """Ids, decimals and times as strings; None stays None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _list(value: Any) -> list[str]:
    return [str(v) for v in (value or []) if v is not None and str(v) != ""]


def _dict(value: Any) -> dict[str, Any]:
    return json.loads(json.dumps(value, default=str)) if isinstance(value, dict) else {}


async def _rows(db: AsyncSession, stmt: Any) -> list[Any]:
    return list((await db.execute(stmt)).scalars().all())


def _builtin_filter_parts(rule: GuardrailRule) -> tuple[dict[str, Any] | None, int | None]:
    from runledger_api.services.guardrails import (  # noqa: PLC0415
        _SEVERITY_THRESHOLDS,
        BUILTIN_FILTERS,
    )

    name = rule.template_id or rule.name.lower().replace(" ", "_")
    definition = BUILTIN_FILTERS.get(name)
    threshold = _SEVERITY_THRESHOLDS.get(rule.severity, 2)
    finite = int(threshold) if threshold != float("inf") else None
    if not definition:
        return {
            "name": name,
            "display_name": name,
            "known": False,
            "keywords": [],
            "patterns": [],
        }, finite
    return (
        {
            "name": name,
            "display_name": str(definition.get("name") or name),
            "known": True,
            "keywords": [str(k) for k in definition.get("keywords", [])],
            "patterns": [str(p) for p in definition.get("patterns", [])],
        },
        finite,
    )


def _guardrail_item(rule: GuardrailRule) -> dict[str, Any]:
    has_logic = rule.rule_type in {"custom", "template"} and bool(rule.logic)
    item: dict[str, Any] = {
        "guardrail_id": str(rule.id),
        "name": rule.name,
        "mode": rule.mode,
        "rule_type": rule.rule_type,
        "template_id": rule.template_id,
        "severity": rule.severity,
        "priority": int(rule.priority or 0),
        "skip_system_messages": bool(rule.skip_system_messages),
        "config": _dict(rule.config),
        "evaluable": not has_logic,
        "builtin_filter": None,
        "threshold": None,
        "logic_sha256": hashlib.sha256(rule.logic.encode()).hexdigest() if rule.logic else None,
    }
    if rule.rule_type == "builtin_filter":
        item["builtin_filter"], item["threshold"] = _builtin_filter_parts(rule)
    return item


# Providers whose chat completions the gateway calls directly over an OpenAI-compatible
# endpoint (routers/gateway_shared._runtime_direct_provider_request).
_OPENAI_COMPATIBLE = frozenset(
    {"openai", "anthropic", "ollama", "vllm", "local", "groq", "mistral", "custom"}
)


def _egress_target(route: GatewayRoute) -> dict[str, Any]:
    """The request-time SSRF check of a route's base_url (check_base_url), split into
    what is static (refused URL, skipped host) and the host a consumer must resolve."""
    from urllib.parse import urlsplit  # noqa: PLC0415

    from runledger_api.services.egress import _allowlisted  # noqa: PLC0415
    from runledger_api.services.provider_credentials import (  # noqa: PLC0415
        _LOCAL_PROVIDERS,
        _local_model_hosts,
    )

    out: dict[str, Any] = {
        "egress_check": False,
        "egress_host": None,
        "egress_port": None,
        "egress_error": None,
    }
    url = route.base_url
    if not url:
        return out
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if (route.provider or "").lower() in _LOCAL_PROVIDERS and host in _local_model_hosts():
        return out
    if parts.scheme not in {"http", "https"}:
        out["egress_error"] = "Destination URL must use http or https"
        return out
    if not parts.hostname:
        out["egress_error"] = "Destination URL must include a host"
        return out
    port = parts.port
    if settings.egress_allow_private or _allowlisted(parts.hostname):
        return out
    out.update(egress_check=True, egress_host=parts.hostname, egress_port=port)
    return out


def _provider_target(route: GatewayRoute) -> dict[str, Any]:
    """How the gateway calls the route's provider (schema ``ProviderTarget``): the same
    URL and credential variable ``_runtime_direct_provider_request`` uses, never the key."""
    import os  # noqa: PLC0415

    from runledger_api.services.provider_credentials import (  # noqa: PLC0415
        _OPENAI_COMPATIBLE_DEFAULTS,
        env_var_allowed,
    )

    provider = (route.provider or "").lower()
    try:
        egress = _egress_target(route)
    except ValueError:  # an invalid port: the preflight raises, so it decides
        return {"mode": "python_preflight"}
    base: dict[str, Any] = {"url": None, "auth": None, "key_env_var": None, **egress}
    if provider in _OPENAI_COMPATIBLE:
        if provider == "custom" and not route.base_url:
            return {"mode": "python_adapter", **base}
        default_key: str | None
        if provider in ("ollama", "local"):
            default_url = os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434/v1")
            default_key = None
        elif provider == "vllm":
            default_url = os.getenv("VLLM_BASE_URL", "http://host.docker.internal:8001/v1")
            default_key = None
        else:
            default_url, default_key = _OPENAI_COMPATIBLE_DEFAULTS.get(
                provider, ("https://api.openai.com/v1", "OPENAI_API_KEY")
            )
        url = (route.base_url or default_url).rstrip("/")
        name = route.api_key_env_var or default_key
        return {
            **base,
            "mode": "direct_http",
            "url": f"{url}/chat/completions",
            "auth": "bearer",
            "key_env_var": name if name and env_var_allowed(name, provider) else None,
        }
    if provider == "azure":
        endpoint = (route.base_url or "").rstrip("/")
        if not endpoint:
            return {"mode": "python_adapter", **base}
        cfg = route.config or {}
        deployment = cfg.get("deployment_name") or route.target_model
        api_version = cfg.get("api_version") or "2024-02-01"
        name = route.api_key_env_var or "AZURE_OPENAI_API_KEY"
        return {
            **base,
            "mode": "direct_http",
            "url": (
                f"{endpoint}/openai/deployments/{deployment}/chat/completions"
                f"?api-version={api_version}"
            ),
            "auth": "azure",
            "key_env_var": name if env_var_allowed(name, provider) else None,
        }
    if provider in ("vertex", "bedrock"):
        # Provider-specific payloads and signed or OAuth-token requests.
        return {"mode": "python_preflight", **base}
    return {"mode": "python_adapter", **base}


async def _route_prices(
    db: AsyncSession, workspace_id: uuid.UUID, routes: list[GatewayRoute]
) -> dict[tuple[str, str], tuple[str | None, dict[str, str] | None]]:
    """(provider profile id, current price) per (provider, model) of the routes."""
    from runledger_api.services.budgets import resolve_provider_profile_id  # noqa: PLC0415
    from runledger_api.services.pricing import get_effective_pricing  # noqa: PLC0415

    out: dict[tuple[str, str], tuple[str | None, dict[str, str] | None]] = {}
    for route in routes:
        pair = (route.provider, route.target_model)
        if pair in out:
            continue
        profile_id = await resolve_provider_profile_id(
            db, workspace_id, route.provider, route.target_model
        )
        row = await get_effective_pricing(
            db, provider=route.provider, model=route.target_model, workspace_id=workspace_id
        )
        price = (
            {
                "input_per_1m": str(row.input_cost_per_1m),
                "output_per_1m": str(row.output_cost_per_1m),
            }
            if row is not None
            else None
        )
        out[pair] = (profile_id, price)
    return out


def _redaction_patterns() -> list[dict[str, str]]:
    from runledger_api.services.gateway_redact import _PATTERNS  # noqa: PLC0415

    names = ("email", "phone", "ssn", "card")
    return [
        {
            "name": names[i] if i < len(names) else f"pattern_{i}",
            "pattern": p.pattern,
            "replacement": r,
        }
        for i, (p, r) in enumerate(_PATTERNS)
    ]


def _severity_thresholds() -> dict[str, int]:
    from runledger_api.services.guardrails import _SEVERITY_THRESHOLDS  # noqa: PLC0415

    return {k: int(v) for k, v in _SEVERITY_THRESHOLDS.items() if v != float("inf")}


async def _principal_ids(db: AsyncSession, keys: list[ApiKey]) -> dict[uuid.UUID, str | None]:
    """The RunLedger user each key acts for (services/sessions.resolve_principal_user_id)."""
    emails = {
        k.created_by
        for k in keys
        if k.user_id is None and k.ownership_type == "user" and k.created_by
    }
    by_email: dict[str, uuid.UUID] = {}
    if emails:
        for user_id, email in (
            await db.execute(select(User.id, User.email).where(User.email.in_(emails)))
        ).all():
            by_email[str(email)] = user_id
    out: dict[uuid.UUID, str | None] = {}
    for k in keys:
        if k.user_id is not None:
            out[k.id] = str(k.user_id)
        elif k.ownership_type == "user" and k.created_by and k.created_by in by_email:
            out[k.id] = str(by_email[k.created_by])
        else:
            out[k.id] = None
    return out


def _markers(body: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything a consumer can't decide from the snapshot alone (see the schema doc)."""
    markers: list[dict[str, Any]] = []

    def add(scope: str, ref: str | None, reason: str, detail: str | None = None) -> None:
        markers.append({"scope": scope, "ref": ref, "reason": reason, "detail": detail})

    # Request-scoped markers are static rules, listed so there is one list to read.
    add("request", None, "prompt_ref", "the request names a managed prompt (body.prompt)")
    add("request", None, "oidc_bearer", "the bearer token is not an API key in api_keys")
    add("request", None, "unknown_api_key", "the key hash is not in api_keys (revoked/expired)")
    add(
        "request",
        None,
        "runaway_hold_lookup",
        "metadata names a run or session and rl:workspace:<id>:runaway_holds is not in Redis",
    )
    # Request opt-ins that call a Python sidecar whatever the routes say.
    add("request", None, "context_compiler", "body.context_compiler, or X-RunLedger-Headroom set")
    add("request", None, "semantic_cache", "body.semantic_cache=true")
    add("request", None, "intelligent_routing", "body.intelligent_routing=true")
    # The exact cache no longer needs Python (Wave 5.5): gateway-rs reads the Redis
    # mirror of the entries (services/gateway.mirror_cache_entry).
    if body["tool_policies"]:
        add("request", None, "tool_policies", "the request offers tools[]")
    group_scoped = (
        any(r["access_group_id"] for r in body["ip_acl"])
        or any(b["scope_type"] == "access_group" for b in body["budgets"])
        or any(g["guardrail_profile"] for g in body["access_groups"] if g["is_active"])
        or any(p["scope_type"] == "access_group" for p in body["tool_policies"])
    )
    if group_scoped:
        add(
            "request",
            None,
            "end_user_principal",
            "an end user id must be mapped to a workspace member (access-group rules exist)",
        )

    for rule in body["guardrails"]["rules"]:
        if not rule["evaluable"] and rule["mode"] in ("pre_call", "both"):
            add("guardrail", rule["guardrail_id"], "custom_guardrail_logic", rule["mode"])
    for partner in body["guardrails"]["partner"]:
        add("guardrail", partner["partner_guardrail_id"], "partner_guardrail", partner["provider"])

    for policy in body["routing_policies"]:
        add("alias", policy["alias"], "routing_policy", policy["policy_type"])
    for group in body["routing_groups"]:
        if group["strategy_type"] in ("round_robin", "latency_optimized"):
            add("alias", group["alias"], "routing_group_strategy", group["strategy_type"])
    regions: dict[str, int] = {}
    for route in body["routes"]:
        if route["region"]:
            regions[route["alias"]] = regions.get(route["alias"], 0) + 1
    for alias, count in sorted(regions.items()):
        if count >= 2:
            add("alias", alias, "region_latency_ranking", f"{count} routes with a region")
    for route in body["routes"]:
        for flag, reason in (
            ("semantic_cache_enabled", "semantic_cache"),
            ("context_compiler_enabled", "context_compiler"),
            ("intelligent_routing_enabled", "intelligent_routing"),
        ):
            if route[flag]:
                add("route", route["route_id"], reason)
        if route["daily_cost_limit_usd"] is not None or route["monthly_cost_limit_usd"] is not None:
            add("route", route["route_id"], "route_cost_cap")
    for agent in body["agents"]:
        if agent["budget_envelope_usd"] is not None:
            add("agent", agent["agent_id"], "agent_envelope")
    return markers


async def build_snapshot_body(db: AsyncSession, workspace_id: uuid.UUID) -> dict[str, Any] | None:
    """The snapshot body for one workspace (validated), or None if the workspace is gone."""
    workspace = await db.get(Workspace, workspace_id)
    if workspace is None:
        return None
    now = datetime.now(UTC)

    keys = await _rows(
        db,
        select(ApiKey)
        .where(
            ApiKey.workspace_id == workspace_id,
            ApiKey.is_session.is_(False),
            ApiKey.revoked_at.is_(None),
            or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > now),
        )
        .order_by(ApiKey.created_at.asc(), ApiKey.id.asc()),
    )
    principals = await _principal_ids(db, keys)
    key_ids = {k.id for k in keys}

    acl = await _rows(
        db,
        select(IpAclRule)
        .where(or_(IpAclRule.workspace_id.is_(None), IpAclRule.workspace_id == workspace_id))
        .order_by(IpAclRule.priority.asc(), IpAclRule.created_at.asc(), IpAclRule.id.asc()),
    )
    # Legacy team rules that never mapped to an access group never match (G-18).
    acl = [
        r
        for r in acl
        if (r.api_key_id is None or r.api_key_id in key_ids)
        and not (r.access_group_id is None and r.team_name)
    ]

    groups = await _rows(
        db,
        select(AccessGroup)
        .where(AccessGroup.workspace_id == workspace_id)
        .order_by(AccessGroup.name.asc(), AccessGroup.id.asc()),
    )
    members: dict[uuid.UUID, list[str]] = {g.id: [] for g in groups}
    if groups:
        for group_id, user_id in (
            await db.execute(
                select(AccessGroupMember.group_id, AccessGroupMember.user_id)
                .where(AccessGroupMember.group_id.in_(list(members)))
                .order_by(AccessGroupMember.user_id.asc())
            )
        ).all():
            members[group_id].append(str(user_id))

    security = (
        await db.execute(
            select(WorkspaceSecuritySettings).where(
                WorkspaceSecuritySettings.workspace_id == workspace_id
            )
        )
    ).scalar_one_or_none()

    tiers = await _rows(
        db,
        select(BudgetTier)
        .where(BudgetTier.workspace_id == workspace_id, BudgetTier.is_active.is_(True))
        .order_by(BudgetTier.name.asc(), BudgetTier.id.asc()),
    )
    budgets = await _rows(
        db,
        select(Budget)
        .where(Budget.workspace_id == workspace_id, Budget.is_active.is_(True))
        .order_by(Budget.created_at.asc(), Budget.id.asc()),
    )
    overrides = (
        await _rows(
            db,
            select(BudgetOverride)
            .where(
                BudgetOverride.budget_id.in_([b.id for b in budgets]),
                BudgetOverride.status == "active",
                BudgetOverride.expires_at > now,
            )
            .order_by(BudgetOverride.starts_at.asc(), BudgetOverride.id.asc()),
        )
        if budgets
        else []
    )
    routing_groups = await _rows(
        db,
        select(GatewayRoutingGroup)
        .where(
            GatewayRoutingGroup.workspace_id == workspace_id,
            GatewayRoutingGroup.is_active.is_(True),
        )
        # Per alias in the preflight's order (list_routing_groups_for_alias).
        .order_by(
            GatewayRoutingGroup.alias.asc(),
            GatewayRoutingGroup.created_at.asc(),
            GatewayRoutingGroup.id.asc(),
        ),
    )
    routes = await _rows(
        db,
        select(GatewayRoute)
        .where(GatewayRoute.workspace_id == workspace_id, GatewayRoute.is_active.is_(True))
        # Per alias in the preflight's order (select_routes: priority, created_at, id).
        .order_by(
            GatewayRoute.alias.asc(),
            GatewayRoute.priority.asc(),
            GatewayRoute.created_at.asc(),
            GatewayRoute.id.asc(),
        ),
    )
    policies = await _rows(
        db,
        select(RoutingPolicy)
        .where(RoutingPolicy.workspace_id == workspace_id, RoutingPolicy.is_active.is_(True))
        .order_by(RoutingPolicy.alias.asc(), RoutingPolicy.created_at.asc()),
    )
    rules = await _rows(
        db,
        select(GuardrailRule)
        .where(GuardrailRule.workspace_id == workspace_id, GuardrailRule.status == "active")
        .order_by(GuardrailRule.priority.asc(), GuardrailRule.id.asc()),
    )
    partners = await _rows(
        db,
        select(PartnerGuardrail)
        .where(
            PartnerGuardrail.workspace_id == workspace_id,
            PartnerGuardrail.status == "active",
            # Only partners the gateway calls (Wave 5.5 #15); the rest change nothing.
            PartnerGuardrail.provider.in_(ENFORCED_PROVIDERS),
        )
        .order_by(PartnerGuardrail.priority.asc(), PartnerGuardrail.id.asc()),
    )
    tag_rules = await _rows(
        db,
        select(AutoTaggingRule)
        .where(AutoTaggingRule.workspace_id == workspace_id, AutoTaggingRule.is_active.is_(True))
        .order_by(AutoTaggingRule.priority.asc(), AutoTaggingRule.id.asc()),
    )
    agents = await _rows(
        db,
        select(Agent)
        .where(Agent.workspace_id == workspace_id)
        .order_by(Agent.name.asc(), Agent.created_at.asc(), Agent.id.asc()),
    )
    tool_policies = await _rows(
        db,
        select(ToolPolicy)
        .where(ToolPolicy.workspace_id == workspace_id, ToolPolicy.is_active.is_(True))
        .order_by(ToolPolicy.priority.asc(), ToolPolicy.id.asc()),
    )
    cache_row = (
        await db.execute(
            select(ResponseCacheConfig)
            .where(ResponseCacheConfig.workspace_id == workspace_id)
            .order_by(ResponseCacheConfig.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    from runledger_api.services.gateway_cache import (  # noqa: PLC0415
        CacheProfile,
        _to_profile,
    )

    profile = CacheProfile() if cache_row is None else _to_profile(cache_row)
    status_value = getattr(workspace.status, "value", workspace.status)
    tenant = await db.get(Tenant, workspace.tenant_id)
    tenant_status = getattr(tenant.status, "value", tenant.status) if tenant else "active"
    prices = await _route_prices(db, workspace_id, routes)

    body: dict[str, Any] = {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "workspace": {
            "workspace_id": str(workspace.id),
            "tenant_id": str(workspace.tenant_id),
            "status": str(status_value),
            "tenant_status": str(tenant_status),
            "is_restricted": bool(workspace.is_restricted),
            "guardrail_bypass": bool(workspace.guardrail_bypass),
            "decision_engine": str(workspace.gateway_decision_engine or "python"),
        },
        "deployment": {
            "trusted_proxies": [
                p.strip() for p in (settings.trusted_proxies or "").split(",") if p.strip()
            ],
            "budget_throttle_rpm": int(settings.budget_throttle_rpm),
        },
        "api_keys": [
            {
                "api_key_id": str(k.id),
                "key_prefix": k.key_prefix,
                "key_hash": k.key_hash,
                "scopes": _list(k.scopes),
                "expires_at": _s(k.expires_at),
                "ownership_type": k.ownership_type,
                "principal_user_id": principals.get(k.id),
                "budget_tier_id": _s(k.budget_tier_id),
                "guardrail_config": _dict(k.guardrail_config),
            }
            for k in keys
        ],
        "ip_acl": [
            {
                "rule_id": str(r.id),
                "workspace_id": _s(r.workspace_id),
                "api_key_id": _s(r.api_key_id),
                "access_group_id": _s(r.access_group_id),
                "cidr": r.cidr,
                "action": r.action,
                "priority": int(r.priority or 0),
            }
            for r in acl
        ],
        "access_groups": [
            {
                "access_group_id": str(g.id),
                "name": g.name,
                "is_active": bool(g.is_active),
                "guardrail_profile": g.guardrail_profile,
                "member_user_ids": members.get(g.id, []),
            }
            for g in groups
        ],
        "required_metadata": {
            "fields": _list(getattr(security, "required_metadata_fields", None)),
            "mode": str(getattr(security, "required_metadata_mode", None) or "warn"),
        },
        "budget_tiers": [
            {
                "budget_tier_id": str(t.id),
                "name": t.name,
                "max_spend_usd": _s(t.max_spend_usd),
                "period_type": t.period_type,
                "rpm_limit": t.rpm_limit,
                "tpm_limit": t.tpm_limit,
                "allowed_models": _list(t.allowed_models),
                "is_default": bool(t.is_default),
            }
            for t in tiers
        ],
        "budgets": [
            {
                "budget_id": str(b.id),
                "scope_type": b.scope_type,
                "scope_id": b.scope_id,
                "api_key_id": _s(b.api_key_id),
                "period_type": b.period_type,
                "limit_usd": _s(b.limit_usd) or "0",
                "action": b.action,
                "downgrade_to_model": b.downgrade_to_model,
            }
            for b in budgets
        ],
        "budget_overrides": [
            {
                "override_id": str(o.id),
                "budget_id": str(o.budget_id),
                "override_limit_usd": _s(o.override_limit_usd) or "0",
                "starts_at": _s(o.starts_at) or "",
                "expires_at": _s(o.expires_at) or "",
            }
            for o in overrides
        ],
        "routing_groups": [
            {
                "routing_group_id": str(g.id),
                "alias": g.alias,
                "name": g.name,
                "match_tags": _list(g.match_tags),
                "default_tags": _list(g.default_tags),
                "strategy_type": g.strategy_type,
                "strategy_config": _dict(g.strategy_config),
            }
            for g in routing_groups
        ],
        "routes": [
            {
                "route_id": str(r.id),
                "alias": r.alias,
                "routing_group_id": _s(r.routing_group_id),
                "provider": r.provider,
                "target_model": r.target_model,
                "base_url": r.base_url,
                "api_key_env_var": r.api_key_env_var,
                "priority": int(r.priority or 0),
                "region": r.region,
                "required_tags": _list(r.required_tags),
                "excluded_tags": _list(r.excluded_tags),
                "retry_count": r.retry_count,
                "timeout_ms": r.timeout_ms,
                "cooldown_seconds": r.cooldown_seconds,
                "config": _dict(r.config),
                "fallback_config": _dict(r.fallback_config),
                "mirror_config": _dict(r.mirror_config),
                "semantic_cache_enabled": bool(r.semantic_cache_enabled),
                "context_compiler_enabled": bool(r.context_compiler_enabled),
                "context_compiler_config": _dict(r.context_compiler_config),
                "intelligent_routing_enabled": bool(r.intelligent_routing_enabled),
                "routing_config": _dict(r.routing_config),
                "pii_redaction_enabled": bool(r.pii_redaction_enabled),
                "per_user_rpm_limit": r.per_user_rpm_limit,
                "daily_cost_limit_usd": _s(r.daily_cost_limit_usd),
                "monthly_cost_limit_usd": _s(r.monthly_cost_limit_usd),
                "provider_profile_id": prices[(r.provider, r.target_model)][0],
                "price": prices[(r.provider, r.target_model)][1],
                "provider_target": _provider_target(r),
            }
            for r in routes
        ],
        "routing_policies": [
            {
                "policy_id": str(p.id),
                "alias": p.alias,
                "policy_type": p.policy_type,
                "config": _dict(p.config),
            }
            for p in policies
        ],
        "guardrails": {
            "rules": [_guardrail_item(r) for r in rules],
            "partner": [
                {
                    "partner_guardrail_id": str(p.id),
                    "provider": p.provider,
                    "name": p.name,
                    "mode": p.mode,
                    "priority": int(p.priority or 0),
                    "fallback_action": p.fallback_action,
                    "timeout_ms": int(p.timeout_ms or 0),
                }
                for p in partners
            ],
            "severity_thresholds": _severity_thresholds(),
        },
        "pii_redaction": {"patterns": _redaction_patterns()},
        "auto_tag_rules": [
            {
                "rule_id": str(r.id),
                "name": r.name,
                "match_type": r.match_type,
                "match_field": r.match_field,
                "match_pattern": r.match_pattern,
                "tag_key": r.tag_key,
                "tag_value": r.tag_value,
                "priority": int(r.priority or 0),
            }
            for r in tag_rules
        ],
        "agents": [
            {
                "agent_id": str(a.id),
                "name": a.name,
                "status": a.status,
                "allowed_aliases": _list(a.allowed_aliases),
                "budget_envelope_usd": _s(a.budget_envelope),
            }
            for a in agents
        ],
        "tool_policies": [
            {
                "tool_policy_id": str(p.id),
                "name": p.name,
                "tool_name": p.tool_name,
                "action": p.action,
                "condition_type": p.condition_type,
                "condition_config": _dict(p.condition_config),
                "scope_type": str(p.scope_type or "workspace").strip("'"),
                "scope_id": _s(p.scope_id),
                "priority": int(p.priority or 0),
            }
            for p in tool_policies
        ],
        "cache_profile": {
            "cache_profile_id": _s(profile.id),
            "is_enabled": bool(profile.is_enabled),
            "ttl_seconds": int(profile.ttl_seconds),
            "max_entries": profile.max_entries,
            "similarity_threshold": (
                format(Decimal(str(profile.similarity_threshold)), "f")
                if profile.similarity_threshold is not None
                else None
            ),
            "scope_models": sorted(profile.scope_models),
        },
        "requires_python": [],
    }
    body["requires_python"] = _markers(body)
    # Validate against the published schema before anything is signed.
    GatewayRuleSnapshotBody.model_validate(body)
    return body


# ── Publish ──────────────────────────────────────────────────────────────────

# KEYS: snapshot hash, key index, this workspace's key-hash set
# ARGV: version, workspace_id, channel, message, fields (JSON object), key hashes (JSON list)
# Refuses to replace a newer version (returns 0); re-publishing the same version is fine.
_PUBLISH_SCRIPT = """
local current = redis.call('HGET', KEYS[1], 'version')
if current and tonumber(current) > tonumber(ARGV[1]) then
  return 0
end
local fields = cjson.decode(ARGV[5])
for k, v in pairs(fields) do
  redis.call('HSET', KEYS[1], k, v)
end
local wanted = cjson.decode(ARGV[6])
local keep = {}
for _, h in ipairs(wanted) do keep[h] = true end
for _, h in ipairs(redis.call('SMEMBERS', KEYS[3])) do
  if not keep[h] then
    redis.call('SREM', KEYS[3], h)
    if redis.call('HGET', KEYS[2], h) == ARGV[2] then redis.call('HDEL', KEYS[2], h) end
  end
end
for _, h in ipairs(wanted) do
  redis.call('SADD', KEYS[3], h)
  redis.call('HSET', KEYS[2], h, ARGV[2])
end
redis.call('PUBLISH', ARGV[3], ARGV[4])
return 1
"""

_DELETE_SCRIPT = """
for _, h in ipairs(redis.call('SMEMBERS', KEYS[3])) do
  if redis.call('HGET', KEYS[2], h) == ARGV[1] then redis.call('HDEL', KEYS[2], h) end
end
redis.call('DEL', KEYS[1], KEYS[3])
redis.call('PUBLISH', ARGV[2], ARGV[3])
return 1
"""


@dataclass
class PublishResult:
    workspace_id: str
    version: int | None
    changed: bool
    size_bytes: int
    deleted: bool = False
    latency_ms: float | None = None


async def _redis() -> Any:
    from runledger_api.core.redis import get_redis  # noqa: PLC0415

    return await get_redis()


async def publish_workspace(
    workspace_id: uuid.UUID | str,
    *,
    trigger: str,
    committed_at: float | None = None,
    db: AsyncSession | None = None,
    redis: Any = None,
) -> PublishResult:
    """Build, version, sign and publish one workspace's snapshot.

    ``committed_at`` (``time.perf_counter()`` when the audited change committed) makes
    the result carry the publish latency. Uses its own session unless one is given."""
    ws = uuid.UUID(str(workspace_id))
    if db is None:
        from runledger_api.core.db import AsyncSessionLocal  # noqa: PLC0415

        async with AsyncSessionLocal() as own:
            return await publish_workspace(
                ws, trigger=trigger, committed_at=committed_at, db=own, redis=redis
            )
    redis = redis if redis is not None else await _redis()
    if db.get_bind().dialect.name == "postgresql":
        # One publisher per workspace at a time; the build below sees every change
        # committed before the lock was granted, so versions never go backwards.
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"gwsnap:{ws}"})
    body = await build_snapshot_body(db, ws)
    if body is None:
        await db.execute(
            GatewayRuleSnapshot.__table__.delete().where(GatewayRuleSnapshot.workspace_id == ws)
        )
        message = canonical_json({"workspace_id": str(ws), "deleted": True})
        await redis.eval(
            _DELETE_SCRIPT, 3, redis_key(ws), KEY_INDEX, _key_set(ws), str(ws),
            INVALIDATE_CHANNEL, message,
        )  # fmt: skip
        await redis.delete(route_health_key(ws))
        await db.commit()
        return PublishResult(str(ws), None, True, 0, deleted=True)

    body_text = canonical_json(body)
    digest = content_hash(body_text)
    now = datetime.now(UTC)
    row = await db.get(GatewayRuleSnapshot, ws, with_for_update=False)
    changed = row is None or row.content_hash != digest
    if row is None:
        row = GatewayRuleSnapshot(workspace_id=ws, version=1, built_at=now)
        db.add(row)
    elif changed:
        row.version = int(row.version) + 1
        row.built_at = now
    row.content_hash = digest
    row.size_bytes = len(body_text.encode("utf-8"))
    row.fallback_markers = len(body["requires_python"])
    row.published_at = now
    row.trigger = trigger[:64]

    built_at = _s(row.built_at) or _s(now) or ""
    version = int(row.version)
    signature = sign(str(ws), version, built_at, body_text)
    fields = {
        "schema": SCHEMA_NAME,
        "schema_version": str(SCHEMA_VERSION),
        "workspace_id": str(ws),
        "version": str(version),
        "built_at": built_at,
        "published_at": _s(now) or "",
        "content_hash": digest,
        "signature": signature,
        "body": body_text,
    }
    message = canonical_json(
        {
            "workspace_id": str(ws),
            "version": version,
            "content_hash": digest,
            "built_at": built_at,
            "trigger": trigger,
        }
    )
    key_hashes = [k["key_hash"] for k in body["api_keys"]]
    written = await redis.eval(
        _PUBLISH_SCRIPT, 3, redis_key(ws), KEY_INDEX, _key_set(ws),
        str(version), str(ws), INVALIDATE_CHANNEL, message,
        json.dumps(fields), json.dumps(key_hashes),
    )  # fmt: skip
    latency = (time.perf_counter() - committed_at) * 1000 if committed_at is not None else None
    row.publish_latency_ms = round(latency, 2) if latency is not None else None
    await db.commit()
    await publish_route_health(ws, db=db, redis=redis)
    if not int(written or 0):
        log.warning("gateway_snapshot_older_version_refused", workspace_id=str(ws), version=version)
    log.info(
        "gateway_snapshot_published",
        workspace_id=str(ws),
        version=version,
        changed=changed,
        trigger=trigger,
        size_bytes=row.size_bytes,
        latency_ms=row.publish_latency_ms,
    )
    return PublishResult(str(ws), version, changed, row.size_bytes, latency_ms=latency)


# ── Route health mirror (W5-B) ───────────────────────────────────────────────
#
# Route health is state, not rules, so it is not in the snapshot. The decision engine
# in gateway-rs still has to skip routes in cooldown, so the API mirrors each active
# route's health into one Redis hash per workspace:
#   runledger:gw:route_health:<workspace_id>
#     _at          epoch ms of the last full rewrite (absent = incomplete: fall back)
#     <route_id>   "<cooldown_until epoch ms, 0 = none>:<consecutive failures>:<checked 0|1>"
# Rewritten with every snapshot publish, after every route-result that the API records,
# and for every workspace on each reconciler pass.

ROUTE_HEALTH_PREFIX = "runledger:gw:route_health:"

# KEYS[1] = hash; ARGV = {now_ms, route_id, value, route_id, value, …}. Atomic replace.
_ROUTE_HEALTH_SCRIPT = """
redis.call('DEL', KEYS[1])
redis.call('HSET', KEYS[1], '_at', ARGV[1])
for i = 2, #ARGV, 2 do
  redis.call('HSET', KEYS[1], ARGV[i], ARGV[i + 1])
end
return 1
"""


def route_health_key(workspace_id: uuid.UUID | str) -> str:
    return f"{ROUTE_HEALTH_PREFIX}{workspace_id}"


def route_health_value(
    cooldown_until: datetime | None, failures: int | None, last_checked: datetime | None
) -> str:
    cooldown_ms = 0
    if cooldown_until is not None:
        if cooldown_until.tzinfo is None:
            cooldown_until = cooldown_until.replace(tzinfo=UTC)
        cooldown_ms = int(cooldown_until.timestamp() * 1000)
    return f"{cooldown_ms}:{int(failures or 0)}:{1 if last_checked is not None else 0}"


async def _write_route_health(redis: Any, workspace_id: uuid.UUID | str, rows: list[Any]) -> None:
    args: list[str] = [str(int(time.time() * 1000))]
    for route_id, cooldown_until, failures, last_checked in rows:
        args += [str(route_id), route_health_value(cooldown_until, failures, last_checked)]
    await redis.eval(_ROUTE_HEALTH_SCRIPT, 1, route_health_key(workspace_id), *args)


def _health_columns() -> tuple[Any, ...]:
    return (
        GatewayRoute.id,
        GatewayRoute.cooldown_until,
        GatewayRoute.consecutive_health_failures,
        GatewayRoute.last_health_check_at,
    )


async def publish_route_health(
    workspace_id: uuid.UUID | str, *, db: AsyncSession | None = None, redis: Any = None
) -> None:
    """Rewrite one workspace's route health hash. Never raises (logged): gateway-rs falls
    back to the Python preflight while the hash is missing or incomplete."""
    try:
        ws = uuid.UUID(str(workspace_id))
        if db is None:
            from runledger_api.core.db import AsyncSessionLocal  # noqa: PLC0415

            async with AsyncSessionLocal() as own:
                await publish_route_health(ws, db=own, redis=redis)
                return
        redis = redis if redis is not None else await _redis()
        rows = (
            await db.execute(
                select(*_health_columns()).where(
                    GatewayRoute.workspace_id == ws, GatewayRoute.is_active.is_(True)
                )
            )
        ).all()
        await _write_route_health(redis, ws, [tuple(r) for r in rows])
    except Exception:
        log.warning("gateway_route_health_publish_failed", workspace_id=str(workspace_id))


async def refresh_route_health_all(db: AsyncSession, redis: Any) -> int:
    """Rewrite every workspace's route health hash (reconciler). Returns workspaces written."""
    rows = (
        await db.execute(
            select(GatewayRoute.workspace_id, *_health_columns()).where(
                GatewayRoute.is_active.is_(True)
            )
        )
    ).all()
    by_ws: dict[uuid.UUID, list[Any]] = {
        ws: [] for ws in (await db.execute(select(Workspace.id))).scalars().all()
    }
    for workspace_id, *rest in rows:
        by_ws.setdefault(workspace_id, []).append(tuple(rest))
    for ws, routes in by_ws.items():
        await _write_route_health(redis, ws, routes)
    return len(by_ws)


async def read_published(redis: Any, workspace_id: uuid.UUID | str) -> dict[str, Any] | None:
    """The Redis copy (all fields as strings), or None when there is none."""
    raw = await redis.hgetall(redis_key(workspace_id))
    if not raw:
        return None
    return {
        (k.decode() if isinstance(k, bytes) else str(k)): (
            v.decode() if isinstance(v, bytes) else v
        )
        for k, v in raw.items()
    }


# ── Workspaces an audit event touches ────────────────────────────────────────


async def _workspaces_for(db: AsyncSession, keys: Iterable[str]) -> list[uuid.UUID]:
    """Resolve ``ws:<id>`` / ``tenant:<id>`` / ``global`` into workspace ids."""
    out: set[uuid.UUID] = set()
    tenants: set[uuid.UUID] = set()
    everything = False
    groups: set[uuid.UUID] = set()
    budgets: set[uuid.UUID] = set()
    for key in keys:
        kind, _, value = key.partition(":")
        if kind == "ws":
            out.add(uuid.UUID(value))
        elif kind == "tenant":
            tenants.add(uuid.UUID(value))
        elif kind == "group":
            groups.add(uuid.UUID(value))
        elif kind == "budget":
            budgets.add(uuid.UUID(value))
        else:
            everything = True
    if groups:
        out.update(
            (await db.execute(select(AccessGroup.workspace_id).where(AccessGroup.id.in_(groups))))
            .scalars()
            .all()
        )
    if budgets:
        out.update(
            (await db.execute(select(Budget.workspace_id).where(Budget.id.in_(budgets))))
            .scalars()
            .all()
        )
    if everything:
        out.update((await db.execute(select(Workspace.id))).scalars().all())
    elif tenants:
        out.update(
            (await db.execute(select(Workspace.id).where(Workspace.tenant_id.in_(tenants))))
            .scalars()
            .all()
        )
    return sorted(out, key=str)


def _scope_key(event: AuditEvent) -> str:
    if event.workspace_id:
        return f"ws:{event.workspace_id}"
    if event.tenant_id:
        return f"tenant:{event.tenant_id}"
    return "global"


# ── Session hooks: audited commit → publish ──────────────────────────────────

_DIRTY = "rl_gwsnap_dirty"
_TOUCHED = "rl_gwsnap_touched"
_tasks: set[asyncio.Task[Any]] = set()
_locks: dict[tuple[int, str], asyncio.Lock] = {}
_requested: dict[str, int] = {}
_done: dict[str, int] = {}
# Publishing on commit runs only where the API's own engine and loop live (the API
# process; tests turn it on). Celery tasks run each job in a fresh asyncio.run loop with
# their own engine: there the touched scopes are queued and the task flushes them with
# :func:`flush_worker_pending` (or the reconciler picks them up from the audit log).
_publish_on_commit = False
_worker_pending: dict[str, str] = {}

# Columns that change at runtime without changing a rule (health, counters, usage).
_VOLATILE_COLUMNS: dict[str, frozenset[str]] = {
    "GatewayRoute": frozenset(
        {
            "cooldown_until",
            "consecutive_health_failures",
            "last_health_check_at",
            "disabled_reason",
            "health_auto_disable",
            "updated_at",
        }
    ),
    "ResponseCacheConfig": frozenset(
        {"total_hits", "total_misses", "total_savings_usd", "updated_at"}
    ),
    "PartnerGuardrail": frozenset(
        {"last_health_check", "health_status", "total_calls", "total_cost_usd", "updated_at"}
    ),
    "AccessGroup": frozenset({"member_count", "updated_at"}),
}
# Models where only a few columns feed the snapshot.
_RELEVANT_COLUMNS: dict[str, frozenset[str]] = {
    "Workspace": frozenset(
        {"status", "is_restricted", "guardrail_bypass", "tenant_id", "gateway_decision_engine"}
    ),
    "Tenant": frozenset({"status"}),
    "ApiKey": frozenset(
        {
            "key_hash",
            "scopes",
            "expires_at",
            "revoked_at",
            "is_session",
            "ownership_type",
            "created_by",
            "user_id",
            "budget_tier_id",
            "guardrail_config",
            "workspace_id",
        }
    ),
}


def enable_publish_on_commit(enabled: bool = True) -> None:
    """Publish on commit in this process (the API lifespan and in-process tests)."""
    global _publish_on_commit  # noqa: PLW0603
    _publish_on_commit = enabled


def _source_models() -> dict[type, str]:
    return {model: source.section for source in SNAPSHOT_SOURCES for model in source.models}


def _owner_key(obj: Any) -> str | None:
    name = type(obj).__name__
    if name == "Workspace":
        return f"ws:{obj.id}" if obj.id else None
    if name == "AccessGroupMember":
        return f"group:{obj.group_id}" if obj.group_id else None
    if name == "BudgetOverride":
        return f"budget:{obj.budget_id}" if obj.budget_id else None
    if name == "Tenant":
        return f"tenant:{obj.id}" if obj.id else None
    workspace_id = getattr(obj, "workspace_id", None)
    if workspace_id:
        return f"ws:{workspace_id}"
    return "global" if name in ("IpAclRule", "ProviderPricing") else None


def _rule_changed(obj: Any) -> bool:
    """True when a pending update touches a column the snapshot reads."""
    from sqlalchemy import inspect as sa_inspect  # noqa: PLC0415

    name = type(obj).__name__
    changed = {attr.key for attr in sa_inspect(obj).attrs if attr.history.has_changes()}
    if name in _RELEVANT_COLUMNS:
        return bool(changed & _RELEVANT_COLUMNS[name])
    return bool(changed - _VOLATILE_COLUMNS.get(name, frozenset()))


def _before_flush(session: Session, flush_context: Any, instances: Any) -> None:
    models = _source_models()
    for obj in session.new:
        if isinstance(obj, AuditEvent) and is_snapshot_action(obj.action):
            session.info.setdefault(_DIRTY, {})[_scope_key(obj)] = obj.action
    # Deleting an org removes its workspaces by FK cascade, which no ORM hook sees: look
    # them up now, while they still exist, so their snapshots and key-index entries go.
    for obj in session.deleted:
        if type(obj).__name__ == "Tenant" and getattr(obj, "id", None):
            with session.no_autoflush:
                ids = session.execute(select(Workspace.id).where(Workspace.tenant_id == obj.id))
            for ws in ids.scalars():
                session.info.setdefault(_DIRTY, {})[f"ws:{ws}"] = "org.deleted"
    # Rule rows written through the ORM, audited or not: an unaudited write is still
    # published (and logged), so a missing audit call can't leave gateway-rs stale.
    for bucket, kind in (
        (session.new, "new"),
        (session.dirty, "dirty"),
        (session.deleted, "deleted"),
    ):
        for obj in bucket:
            if type(obj) not in models:
                continue
            if type(obj).__name__ == "ApiKey" and getattr(obj, "is_session", False):
                continue
            if kind == "dirty" and not _rule_changed(obj):
                continue
            if (
                kind == "new"
                and type(obj).__name__ == "WorkspaceSecuritySettings"
                and not obj.required_metadata_fields
            ):
                # The lazily created default row: the snapshot already assumes it.
                continue
            key = _owner_key(obj)
            if key:
                session.info.setdefault(_TOUCHED, {})[key] = f"orm:{type(obj).__name__}"


def _after_commit(session: Session) -> None:
    dirty: dict[str, str] = session.info.pop(_DIRTY, None) or {}
    touched: dict[str, str] = session.info.pop(_TOUCHED, None) or {}
    if not dirty and not touched:
        return
    unaudited = {k: v for k, v in touched.items() if k not in dirty} if not dirty else {}
    if unaudited:
        log.warning("gateway_snapshot_unaudited_change", scopes=sorted(unaudited.items()))
    merged = {**touched, **dirty}
    if not settings.gateway_snapshot_enabled:
        return
    if _publish_on_commit:
        schedule_publish(merged, committed_at=time.perf_counter())
    else:
        _worker_pending.update(merged)


def _after_rollback(session: Session) -> None:
    session.info.pop(_DIRTY, None)
    session.info.pop(_TOUCHED, None)


def schedule_publish(dirty: dict[str, str], *, committed_at: float) -> None:
    """Publish the touched workspaces in the background on the running loop.

    Outside a running loop (sync code) nothing is scheduled; the reconciler picks the
    change up from the audit log instead."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _worker_pending.update(dirty)
        return
    task = loop.create_task(_publish_dirty(dict(dirty), committed_at))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _publish_dirty(dirty: dict[str, str], committed_at: float) -> None:
    try:
        from runledger_api.core.db import AsyncSessionLocal  # noqa: PLC0415

        async with AsyncSessionLocal() as db:
            workspace_ids = await _workspaces_for(db, dirty)
        trigger = _trigger_of(dirty)
        for ws in workspace_ids:
            await _publish_coalesced(str(ws), trigger, committed_at)
    except Exception:
        log.warning("gateway_snapshot_publish_failed", scopes=list(dirty), exc_info=True)


def _trigger_of(dirty: dict[str, str]) -> str:
    values = sorted(set(dirty.values()))
    return values[0] if len(values) == 1 else "audit:multiple"


async def _publish_coalesced(ws: str, trigger: str, committed_at: float | None) -> None:
    """Coalesce bursts: a request already covered by a publish that started after it
    is skipped; at most one publish per workspace runs at a time in this process."""
    _requested[ws] = _requested.get(ws, 0) + 1
    ticket = _requested[ws]
    loop = asyncio.get_running_loop()
    lock = _locks.setdefault((id(loop), ws), asyncio.Lock())
    async with lock:
        if _done.get(ws, 0) >= ticket:
            return
        started = _requested[ws]
        try:
            await publish_workspace(ws, trigger=trigger, committed_at=committed_at)
        except Exception:
            log.warning("gateway_snapshot_publish_failed", workspace_id=ws, exc_info=True)
            return
        _done[ws] = started


def queue_workspaces(workspace_ids: Iterable[uuid.UUID | str], *, trigger: str) -> None:
    """Queue workspaces changed by a Core UPDATE (no ORM object, no audit event) for
    :func:`flush_worker_pending`."""
    for ws in workspace_ids:
        _worker_pending[f"ws:{ws}"] = trigger


async def flush_worker_pending(session_factory: Any) -> int:
    """Publish what this worker process committed (call before a Celery task's loop
    ends). Uses the task's own session factory and a short-lived Redis client."""
    if not _worker_pending or not settings.gateway_snapshot_enabled:
        _worker_pending.clear()
        return 0
    from redis.asyncio import Redis  # noqa: PLC0415

    pending = dict(_worker_pending)
    _worker_pending.clear()
    redis = Redis.from_url(settings.redis_url, encoding="utf-8", decode_responses=True)
    published = 0
    try:
        async with session_factory() as db:
            workspace_ids = await _workspaces_for(db, pending)
        for ws in workspace_ids:
            try:
                async with session_factory() as db:
                    await publish_workspace(ws, trigger=_trigger_of(pending), db=db, redis=redis)
                published += 1
            except Exception:
                log.warning("gateway_snapshot_publish_failed", workspace_id=str(ws), exc_info=True)
    finally:
        await redis.aclose()
    return published


async def drain() -> None:
    """Wait for every publish scheduled so far (tests, shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


_installed = False


def install_snapshot_hooks() -> None:
    global _installed  # noqa: PLW0603
    if _installed:
        return
    sa_event.listen(Session, "before_flush", _before_flush)
    sa_event.listen(Session, "after_commit", _after_commit)
    sa_event.listen(Session, "after_rollback", _after_rollback)
    _installed = True


# ── Rebuild and reconcile ────────────────────────────────────────────────────


async def rebuild_all(*, trigger: str) -> list[PublishResult]:
    """Publish every workspace's snapshot (API start, operator rebuild of all)."""
    from runledger_api.core.db import AsyncSessionLocal  # noqa: PLC0415

    async with AsyncSessionLocal() as db:
        ids = list((await db.execute(select(Workspace.id).order_by(Workspace.id))).scalars())
    results = []
    for ws in ids:
        try:
            results.append(await publish_workspace(ws, trigger=trigger))
        except Exception:
            log.warning("gateway_snapshot_publish_failed", workspace_id=str(ws), exc_info=True)
    return results


def _action_filters() -> list[Any]:
    clauses = []
    for source in SNAPSHOT_SOURCES:
        for pattern in source.actions:
            if pattern.endswith((".", "_")):
                clauses.append(AuditEvent.action.like(pattern.replace("_", r"\_") + "%"))
            else:
                clauses.append(AuditEvent.action == pattern)
    return clauses


async def stale_workspaces(db: AsyncSession, redis: Any, *, window_s: int) -> list[uuid.UUID]:
    """Workspaces whose published snapshot may be behind:

    * no snapshot row yet;
    * a snapshot-relevant audit event newer than the last publish (in the window);
    * the Redis copy is missing or holds another version than the database row."""
    since = datetime.now(UTC) - timedelta(seconds=window_s)
    rows = {r.workspace_id: r for r in await _rows(db, select(GatewayRuleSnapshot))}
    all_ids = list((await db.execute(select(Workspace.id))).scalars().all())
    stale: set[uuid.UUID] = {ws for ws in all_ids if ws not in rows}

    events = (
        await db.execute(
            select(AuditEvent.workspace_id, AuditEvent.tenant_id, AuditEvent.created_at, AuditEvent.action)
            .where(AuditEvent.created_at >= since, or_(*_action_filters()))
        )
    ).all()  # fmt: skip
    for workspace_id, tenant_id, created_at, action in events:
        if action in IGNORED_ACTIONS:
            continue
        if workspace_id is not None:
            targets = [workspace_id]
        elif tenant_id is not None:
            targets = list(
                (await db.execute(select(Workspace.id).where(Workspace.tenant_id == tenant_id)))
                .scalars()
                .all()
            )
        else:
            targets = all_ids
        for ws in targets:
            row = rows.get(ws)
            if row is None or (created_at and row.published_at < created_at):
                stale.add(ws)

    for ws, row in rows.items():
        if ws in stale:
            continue
        try:
            version = await redis.hget(redis_key(ws), "version")
        except Exception:
            continue
        if version is None or int(version) != int(row.version):
            stale.add(ws)
    stale.update(await orphaned_workspaces(redis, set(all_ids)))
    return sorted(stale, key=str)


async def orphaned_workspaces(redis: Any, existing: set[uuid.UUID]) -> set[uuid.UUID]:
    """Workspaces with a snapshot in Redis but no row in Postgres (removed by a path no
    hook saw). Publishing one deletes its snapshot and its key-index entries."""
    orphans: set[uuid.UUID] = set()
    try:
        async for raw in redis.scan_iter(match=f"{REDIS_PREFIX}*", count=500):
            name = raw.decode() if isinstance(raw, bytes) else str(raw)
            try:
                ws = uuid.UUID(name.removeprefix(REDIS_PREFIX).removesuffix(":keyhashes"))
            except ValueError:
                continue
            if ws not in existing:
                orphans.add(ws)
    except Exception:
        log.warning("gateway_snapshot_orphan_scan_failed", exc_info=True)
    return orphans


async def reconcile_once(*, window_s: int | None = None) -> list[PublishResult]:
    """Republish what :func:`stale_workspaces` finds. One replica at a time."""
    from runledger_api.core.db import AsyncSessionLocal  # noqa: PLC0415

    interval = max(int(settings.gateway_snapshot_reconcile_seconds or 0), 1)
    window = window_s if window_s is not None else max(interval * 4, 300)
    redis = await _redis()
    try:
        got = await redis.set(_RECONCILE_LOCK, "1", nx=True, ex=max(interval - 1, 1))
    except Exception:
        log.warning("gateway_snapshot_reconcile_lock_failed", exc_info=True)
        return []
    if not got:
        return []
    async with AsyncSessionLocal() as db:
        stale = await stale_workspaces(db, redis, window_s=window)
        try:
            await refresh_route_health_all(db, redis)
        except Exception:
            log.warning("gateway_route_health_refresh_failed", exc_info=True)
    results = []
    for ws in stale:
        try:
            results.append(await publish_workspace(ws, trigger="reconcile"))
        except Exception:
            log.warning("gateway_snapshot_publish_failed", workspace_id=str(ws), exc_info=True)
    return results


async def run_reconciler(stop: asyncio.Event) -> None:
    """API background loop: rebuild every workspace once, then reconcile periodically."""
    try:
        await rebuild_all(trigger="startup")
    except Exception:
        log.warning("gateway_snapshot_startup_rebuild_failed", exc_info=True)
    interval = int(settings.gateway_snapshot_reconcile_seconds or 0)
    if interval <= 0:
        return
    while not stop.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
        if stop.is_set():
            break
        try:
            await reconcile_once()
        except Exception:
            log.warning("gateway_snapshot_reconcile_failed", exc_info=True)


# ── Operator views ───────────────────────────────────────────────────────────


def _age(value: datetime | None) -> float | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return round(max(0.0, (datetime.now(UTC) - value).total_seconds()), 1)


async def snapshot_status(db: AsyncSession, redis: Any, workspace_id: uuid.UUID) -> dict[str, Any]:
    row = await db.get(GatewayRuleSnapshot, workspace_id)
    redis_version: int | None = None
    try:
        raw = await redis.hget(redis_key(workspace_id), "version")
        redis_version = int(raw) if raw is not None else None
    except Exception:
        redis_version = None
    if row is None:
        return {
            "workspace_id": str(workspace_id),
            "published": False,
            "in_redis": redis_version is not None,
            "redis_version": redis_version,
        }
    return {
        "workspace_id": str(workspace_id),
        "published": True,
        "version": int(row.version),
        "content_hash": row.content_hash,
        "size_bytes": int(row.size_bytes),
        "fallback_markers": int(row.fallback_markers or 0),
        "built_at": _s(row.built_at),
        "published_at": _s(row.published_at),
        "age_seconds": _age(row.built_at),
        "trigger": row.trigger,
        "publish_latency_ms": row.publish_latency_ms,
        "in_redis": redis_version == int(row.version),
        "redis_version": redis_version,
    }


async def snapshot_summary(db: AsyncSession, redis: Any) -> dict[str, Any]:
    """Platform-wide numbers for the System Status page."""
    rows = await _rows(db, select(GatewayRuleSnapshot))
    workspaces = int((await db.execute(select(func.count()).select_from(Workspace))).scalar() or 0)
    missing_in_redis = 0
    for row in rows[:500]:
        try:
            version = await redis.hget(redis_key(row.workspace_id), "version")
        except Exception:
            version = None
        if version is None or int(version) != int(row.version):
            missing_in_redis += 1
    built = [r.built_at for r in rows if r.built_at is not None]
    published = [r.published_at for r in rows if r.published_at is not None]
    latencies = sorted(r.publish_latency_ms for r in rows if r.publish_latency_ms is not None)
    newest = max(rows, key=lambda r: r.published_at, default=None)
    if not settings.gateway_snapshot_enabled:
        state = "disabled"
    elif workspaces and not rows:
        state = "starting"
    elif missing_in_redis or len(rows) < workspaces:
        state = "degraded"
    else:
        state = "ok"
    return {
        "status": state,
        "workspaces": workspaces,
        "published": len(rows),
        "not_in_redis": missing_in_redis,
        "max_version": max((int(r.version) for r in rows), default=None),
        "newest_built_at": _s(max(built)) if built else None,
        "oldest_built_at": _s(min(built)) if built else None,
        "last_published_at": _s(max(published)) if published else None,
        "max_age_seconds": _age(min(built)) if built else None,
        "total_size_bytes": sum(int(r.size_bytes) for r in rows),
        "fallback_markers": sum(int(r.fallback_markers or 0) for r in rows),
        "last_publish_latency_ms": newest.publish_latency_ms if newest is not None else None,
        "max_publish_latency_ms": latencies[-1] if latencies else None,
        "reconcile_seconds": int(settings.gateway_snapshot_reconcile_seconds or 0),
    }
