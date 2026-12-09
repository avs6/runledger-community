"""
The gateway rule snapshot, schema version 1 (W5-A).

A per-workspace, read-only copy of every rule the gateway preflight decides from,
published by the API to Redis for gateway-rs (``services/gateway_snapshot.py``). The
rules are only ever created, edited and audited through the API; this document is how
they reach the data plane. ``docs/gateway/rule-snapshot.mdx`` describes it in prose and
``docs/reference/gateway-rule-snapshot.schema.json`` is generated from these models
(``python -m runledger_api.schemas.gateway_snapshot``; a unit test keeps it current).

Conventions, so another language can read it without guessing:

* ids are lowercase UUID strings; times are ISO-8601 UTC strings; money is a decimal
  string (``"12.500000"``), never a float;
* lists are ordered the way the preflight evaluates them (priority, then creation);
* consumers must ignore fields they don't know (additive changes keep
  ``schema_version``; a breaking change bumps it, and a consumer that doesn't know the
  version falls back to the Python preflight);
* ``requires_python`` lists everything a consumer cannot decide from the snapshot
  alone; a request that touches any of them takes the Python preflight.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_NAME = "runledger.gateway.rule_snapshot"
SCHEMA_VERSION = 1


class _Strict(BaseModel):
    # The producer validates what it writes; consumers ignore unknown fields.
    model_config = ConfigDict(extra="forbid")


# ── Fallback markers ──────────────────────────────────────────────────────────

FallbackScope = Literal["workspace", "request", "alias", "route", "guardrail", "agent", "api_key"]

FallbackReason = Literal[
    # A pre-call guardrail runs sandboxed Python logic (custom or template rules).
    "custom_guardrail_logic",
    # A partner (third-party / LLM) guardrail is configured.
    "partner_guardrail",
    # An active routing policy picks the route (random splits, stats or pricing).
    "routing_policy",
    # A routing group strategy needs live stats or randomness (round_robin, latency_optimized).
    "routing_group_strategy",
    # Two or more routes of the alias carry a region: ranked by 24 h latency stats.
    "region_latency_ranking",
    # The route turns on a Python-side sidecar stage.
    "semantic_cache",
    "context_compiler",
    "intelligent_routing",
    # The route has a daily / monthly cost cap summed in Postgres.
    "route_cost_cap",
    # The agent has a monthly envelope summed from agent runs in Postgres.
    "agent_envelope",
    # Request-scoped (static): see docs/gateway/rule-snapshot.mdx.
    "prompt_ref",
    "oidc_bearer",
    "tool_policies",
    "exact_cache_lookup",
    "end_user_principal",
    "unknown_api_key",
    "runaway_hold_lookup",
]


class FallbackMarker(_Strict):
    scope: FallbackScope
    # The id or alias the marker applies to; None for workspace / request scope.
    ref: str | None = None
    reason: FallbackReason
    detail: str | None = None


# ── Sections ──────────────────────────────────────────────────────────────────


class WorkspaceSection(_Strict):
    workspace_id: str
    tenant_id: str
    status: str
    # The org's status (active / suspended): a suspended org's keys are refused (403).
    tenant_status: str
    is_restricted: bool
    guardrail_bypass: bool
    # Which engine decides this workspace's gateway requests (W5-B): python (the
    # preflight), shadow (the preflight decides, the Rust engine is compared) or rust.
    decision_engine: Literal["python", "shadow", "rust"]


class DeploymentSection(_Strict):
    # TRUSTED_PROXIES of the API (IPs / CIDRs). gateway-rs has its own
    # RUNLEDGER_GATEWAY_TRUSTED_PROXIES for the socket peer; both must agree.
    trusted_proxies: list[str]
    # BUDGET_THROTTLE_RPM: requests per minute a throttled (over-limit) budget allows.
    budget_throttle_rpm: int


class ApiKeyRule(_Strict):
    api_key_id: str
    key_prefix: str
    # HMAC-SHA256 of the raw key with the API key pepper (services/auth.py).
    key_hash: str
    scopes: list[str]
    expires_at: str | None
    ownership_type: str | None
    principal_user_id: str | None
    budget_tier_id: str | None
    guardrail_config: dict[str, Any]


class IpAclRuleItem(_Strict):
    rule_id: str
    # None = a global rule (applies to every workspace).
    workspace_id: str | None
    api_key_id: str | None
    access_group_id: str | None
    cidr: str
    action: str
    priority: int


class AccessGroupItem(_Strict):
    access_group_id: str
    name: str
    is_active: bool
    guardrail_profile: str | None
    member_user_ids: list[str]


class RequiredMetadataSection(_Strict):
    fields: list[str]
    # "warn" adds metadata_warn to the decision; "reject" answers 400.
    mode: str


class BudgetTierItem(_Strict):
    budget_tier_id: str
    name: str
    max_spend_usd: str | None
    period_type: str
    rpm_limit: int | None
    tpm_limit: int | None
    allowed_models: list[str]
    is_default: bool


class BudgetItem(_Strict):
    budget_id: str
    scope_type: str
    scope_id: str | None
    api_key_id: str | None
    period_type: str
    limit_usd: str
    action: str
    downgrade_to_model: str | None


class BudgetOverrideItem(_Strict):
    override_id: str
    budget_id: str
    override_limit_usd: str
    starts_at: str
    expires_at: str


class RoutingGroupItem(_Strict):
    routing_group_id: str
    alias: str
    name: str
    match_tags: list[str]
    default_tags: list[str]
    strategy_type: str
    strategy_config: dict[str, Any]


class RoutePrice(_Strict):
    # USD per million tokens, as the ledger prices a call to this route now
    # (services/pricing.get_effective_pricing), as decimal strings.
    input_per_1m: str
    output_per_1m: str


class ProviderTarget(_Strict):
    """How the gateway calls this route's provider, without any secret.

    ``direct_http``: POST ``url`` with the key read from the gateway's own environment
    variable ``key_env_var`` (None: no key, or a variable the API refuses to read), sent
    as ``Authorization: Bearer`` (``auth`` = bearer) or ``api-key`` (azure; ``none`` when
    unset). ``python_adapter``: the call goes through the API's provider bridge.
    ``python_preflight``: the request body or URL is provider-specific (Vertex, Bedrock):
    a consumer can't prepare it and falls back to the Python preflight."""

    mode: Literal["direct_http", "python_adapter", "python_preflight"]
    url: str | None = None
    auth: Literal["bearer", "azure"] | None = None
    key_env_var: str | None = None
    # SSRF check of base_url on every request (services/provider_credentials.check_base_url):
    # ``egress_host`` must resolve only to public addresses unless ``egress_check`` is
    # False (no base_url, a local-model host, an allow-listed host or EGRESS_ALLOW_PRIVATE).
    # ``egress_error`` is set when the URL itself is refused (scheme, missing host).
    egress_check: bool = False
    egress_host: str | None = None
    egress_port: int | None = None
    egress_error: str | None = None


class RouteItem(_Strict):
    route_id: str
    alias: str
    routing_group_id: str | None
    provider: str
    target_model: str
    base_url: str | None
    api_key_env_var: str | None
    priority: int
    region: str | None
    required_tags: list[str]
    excluded_tags: list[str]
    retry_count: int | None
    timeout_ms: int | None
    cooldown_seconds: int | None
    config: dict[str, Any]
    fallback_config: dict[str, Any]
    mirror_config: dict[str, Any]
    semantic_cache_enabled: bool
    context_compiler_enabled: bool
    context_compiler_config: dict[str, Any]
    intelligent_routing_enabled: bool
    routing_config: dict[str, Any]
    pii_redaction_enabled: bool
    per_user_rpm_limit: int | None
    daily_cost_limit_usd: str | None
    monthly_cost_limit_usd: str | None
    # The provider pricing row (provider profile) the route bills under, for
    # provider_profile budgets (services/budgets.resolve_provider_profile_id).
    provider_profile_id: str | None
    # The route's current price; None when its model has no price.
    price: RoutePrice | None
    provider_target: ProviderTarget


class RoutingPolicyItem(_Strict):
    policy_id: str
    alias: str
    policy_type: str
    config: dict[str, Any]


class BuiltinFilter(_Strict):
    name: str
    # The filter's display name, used in the block reason ("<display_name>: keyword: …").
    display_name: str
    # False when no built-in filter has this name: the rule always allows.
    known: bool
    keywords: list[str]
    # Python `re` syntax; the snapshot carries them so no consumer hardcodes a copy.
    patterns: list[str]


class GuardrailRuleItem(_Strict):
    guardrail_id: str
    name: str
    mode: str
    rule_type: str
    template_id: str | None
    severity: str
    priority: int
    skip_system_messages: bool
    config: dict[str, Any]
    # True when a consumer can evaluate the rule from this document alone
    # (builtin_filter); False for sandboxed logic (custom / template rules).
    evaluable: bool
    # Set for builtin_filter rules: the resolved filter and the hit threshold.
    builtin_filter: BuiltinFilter | None = None
    threshold: int | None = None
    # sha256 of the rule's logic source, so a consumer can recognise a stock template.
    logic_sha256: str | None = None


class PartnerGuardrailItem(_Strict):
    partner_guardrail_id: str
    provider: str
    name: str
    mode: str
    priority: int
    fallback_action: str
    timeout_ms: int


class GuardrailsSection(_Strict):
    rules: list[GuardrailRuleItem]
    partner: list[PartnerGuardrailItem]
    # Built-in filter severities → number of hits that block (severity "off" never does).
    severity_thresholds: dict[str, int]


class RedactionPattern(_Strict):
    name: str
    pattern: str
    replacement: str


class PiiRedactionSection(_Strict):
    # Applied in this order to every string content part when a route has
    # pii_redaction_enabled (services/gateway_redact.py).
    patterns: list[RedactionPattern]


class AutoTagRuleItem(_Strict):
    rule_id: str
    name: str
    match_type: str
    match_field: str
    match_pattern: str
    tag_key: str
    tag_value: str
    priority: int


class AgentPolicyItem(_Strict):
    agent_id: str
    name: str
    status: str
    allowed_aliases: list[str]
    budget_envelope_usd: str | None


class ToolPolicyItem(_Strict):
    tool_policy_id: str
    name: str
    tool_name: str
    action: str
    condition_type: str | None
    condition_config: dict[str, Any]
    scope_type: str
    scope_id: str | None
    priority: int


class CacheProfileSection(_Strict):
    cache_profile_id: str | None
    is_enabled: bool
    ttl_seconds: int
    max_entries: int | None
    similarity_threshold: str | None
    scope_models: list[str]


class GatewayRuleSnapshotBody(_Strict):
    """The signed body. Everything the preflight decides from, for one workspace."""

    schema_name: Literal["runledger.gateway.rule_snapshot"] = Field(
        default=SCHEMA_NAME, alias="schema"
    )
    schema_version: Literal[1] = SCHEMA_VERSION
    workspace: WorkspaceSection
    deployment: DeploymentSection
    api_keys: list[ApiKeyRule]
    ip_acl: list[IpAclRuleItem]
    access_groups: list[AccessGroupItem]
    required_metadata: RequiredMetadataSection
    budget_tiers: list[BudgetTierItem]
    budgets: list[BudgetItem]
    budget_overrides: list[BudgetOverrideItem]
    routing_groups: list[RoutingGroupItem]
    routes: list[RouteItem]
    routing_policies: list[RoutingPolicyItem]
    guardrails: GuardrailsSection
    pii_redaction: PiiRedactionSection
    auto_tag_rules: list[AutoTagRuleItem]
    agents: list[AgentPolicyItem]
    tool_policies: list[ToolPolicyItem]
    cache_profile: CacheProfileSection
    requires_python: list[FallbackMarker]

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class GatewayRuleSnapshotEnvelope(_Strict):
    """What sits in Redis and what the internal endpoint returns.

    ``signature`` = hex HMAC-SHA256 over the bytes
    ``f"{workspace_id}.{version}.{built_at}.".encode() + body.encode()`` with the
    gateway signing secret (``RUNLEDGER_GATEWAY_EVENT_SIGNING_SECRET`` in gateway-rs,
    ``INGEST_SIGNING_SECRET`` / ``ADMIN_SECRET`` in the API): the same key and the same
    ``workspace.timestamp.body`` shape as the signed runtime events. ``body`` is the
    canonical JSON text of :class:`GatewayRuleSnapshotBody`, verified as raw bytes
    before it is parsed."""

    schema_name: Literal["runledger.gateway.rule_snapshot"] = Field(
        default=SCHEMA_NAME, alias="schema"
    )
    schema_version: int
    workspace_id: str
    version: int
    built_at: str
    content_hash: str
    signature: str
    body: str

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class GatewayRuleSnapshotDocument(BaseModel):
    """Operator view (``GET /gateway/runtime/snapshot``): the envelope with the body parsed."""

    workspace_id: str
    version: int
    built_at: str
    published_at: str | None
    age_seconds: float | None
    content_hash: str
    size_bytes: int
    signature: str
    signature_valid: bool
    in_redis: bool
    snapshot: dict[str, Any]


class GatewayRuleSnapshotStatus(BaseModel):
    """Operator view (``GET /gateway/runtime/snapshot/status``)."""

    workspace_id: str
    published: bool
    version: int | None = None
    content_hash: str | None = None
    size_bytes: int | None = None
    fallback_markers: int | None = None
    built_at: str | None = None
    published_at: str | None = None
    age_seconds: float | None = None
    trigger: str | None = None
    publish_latency_ms: float | None = None
    # The Redis copy: missing, or a different version than the database row.
    in_redis: bool = False
    redis_version: int | None = None


def json_schema() -> dict[str, Any]:
    """JSON Schema (draft 2020-12) of the snapshot body and envelope."""
    body = GatewayRuleSnapshotBody.model_json_schema(by_alias=True)
    envelope = GatewayRuleSnapshotEnvelope.model_json_schema(by_alias=True)
    defs = body.pop("$defs", {})
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://runledger.dev/schemas/gateway-rule-snapshot.v1.json",
        "title": "RunLedger gateway rule snapshot (schema_version 1)",
        "description": (
            "Generated from apps/api/runledger_api/schemas/gateway_snapshot.py; "
            "see docs/gateway/rule-snapshot.mdx."
        ),
        **body,
        "$defs": {**defs, "GatewayRuleSnapshotEnvelope": envelope},
    }


def render_json_schema() -> str:
    return json.dumps(json_schema(), indent=2, sort_keys=True) + "\n"


if __name__ == "__main__":  # pragma: no cover
    print(render_json_schema(), end="")
