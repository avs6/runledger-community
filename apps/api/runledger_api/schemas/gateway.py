"""Pydantic schemas for the Model Gateway endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ── Context Compiler: Headroom (W4) ────────────────────────────────────────────

HEADROOM_MODES = ("cache", "token", "agent")
#: Values of the per-request ``X-RunLedger-Headroom`` header.
HEADROOM_OVERRIDES = ("off", *HEADROOM_MODES)
#: Built-in Headroom compressors a route may pick (``compressors``); ``null`` keeps
#: Headroom's defaults. Kompress (prose) is controlled by ``kompress``.
HEADROOM_COMPRESSORS = (
    "smart_crusher",
    "search",
    "log",
    "tabular",
    "config",
    "html",
    "code_aware",
    "dense_line_elision",
    "image",
)
#: Keys of the stages Headroom replaced. Stored configs that still carry them keep
#: working: the compiler ignores them and returns a deprecation note.
RETIRED_COMPILER_KEYS = frozenset(
    {"compression_model", "compression_rate", "compress_when", "compress_budget_pct"}
)
RETIRED_COMPILER_STAGES = frozenset({"tool_output", "compress"})


class HeadroomSettings(BaseModel):
    """``context_compiler_config.headroom``: the Headroom stage of the Context Compiler.

    ``mode``: ``cache`` (per-session replay; needs ``metadata.session_id``, otherwise
    token mode), ``token`` (stateless, byte-stable) or ``agent`` (lossless only).
    ``verbosity_steering`` asks the model for shorter answers: it changes model
    behaviour, not only the prompt, so it is off unless a route opts in."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    mode: Literal["cache", "token", "agent"] = "cache"
    kompress: bool = True
    compressors: list[str] | None = None
    protect_recent_turns: int = Field(2, ge=0, le=100)
    min_tokens: int = Field(500, ge=0, le=1_000_000)
    lossless_only: bool = False
    verbosity_steering: bool = False

    @field_validator("compressors")
    @classmethod
    def _known_compressors(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        unknown = sorted(set(value) - set(HEADROOM_COMPRESSORS))
        if unknown:
            raise ValueError(
                f"unknown compressor(s): {', '.join(unknown)}; "
                f"choose from {', '.join(HEADROOM_COMPRESSORS)}"
            )
        return list(dict.fromkeys(value))


def validate_context_compiler_config(
    value: dict[str, Any] | None, *, partial: bool = False
) -> dict[str, Any] | None:
    """Validate the ``headroom`` block of a route's ``context_compiler_config``.

    Other keys pass through unchanged (retired keys included, so stored configs and
    older clients keep working). With ``partial`` (a merge update), ``null`` values
    mean "remove this key" and are not validated."""
    if value is None:
        return None
    block = value.get("headroom")
    if block is None:
        return value
    if not isinstance(block, dict):
        raise ValueError("context_compiler_config.headroom must be an object")
    candidate = {k: v for k, v in block.items() if not (partial and v is None)}
    settings = HeadroomSettings.model_validate(candidate)
    if partial:
        sent = {k: getattr(settings, k) for k in candidate}
        return {**value, "headroom": {**sent, **{k: None for k in block if block[k] is None}}}
    return {**value, "headroom": settings.model_dump()}


# ── Route schemas ──────────────────────────────────────────────────────────────


VALID_ROUTING_GROUP_STRATEGIES = {
    "manual",
    "latency_optimized",
    "round_robin",
}


class GatewayRoutingGroupCreate(BaseModel):
    alias: str = Field(..., min_length=1, max_length=128)
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = None
    match_tags: list[str] = Field(default_factory=list)
    default_tags: list[str] = Field(default_factory=list)
    strategy_type: str = Field("manual")
    strategy_config: dict[str, Any] | None = None
    is_active: bool = True

    def model_post_init(self, __context: Any) -> None:  # noqa: ANN401
        if self.strategy_type not in VALID_ROUTING_GROUP_STRATEGIES:
            raise ValueError(
                f"strategy_type must be one of {sorted(VALID_ROUTING_GROUP_STRATEGIES)}"
            )


class GatewayRoutingGroupUpdate(BaseModel):
    alias: str | None = Field(None, min_length=1, max_length=128)
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = None
    match_tags: list[str] | None = None
    default_tags: list[str] | None = None
    strategy_type: str | None = None
    strategy_config: dict[str, Any] | None = None
    is_active: bool | None = None

    def model_post_init(self, __context: Any) -> None:  # noqa: ANN401
        if (
            self.strategy_type is not None
            and self.strategy_type not in VALID_ROUTING_GROUP_STRATEGIES
        ):
            raise ValueError(
                f"strategy_type must be one of {sorted(VALID_ROUTING_GROUP_STRATEGIES)}"
            )


class GatewayRoutingGroupRouteSummary(BaseModel):
    id: uuid.UUID
    alias: str
    provider: str
    target_model: str
    priority: int
    region: str | None = None
    required_tags: list[str] = Field(default_factory=list)
    excluded_tags: list[str] = Field(default_factory=list)
    is_active: bool

    model_config = {"from_attributes": True}


class GatewayRoutingGroupResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    alias: str
    name: str
    description: str | None = None
    match_tags: list[str] = Field(default_factory=list)
    default_tags: list[str] = Field(default_factory=list)
    strategy_type: str = "manual"
    strategy_config: dict[str, Any] | None = None
    is_active: bool
    route_count: int = 0
    routes: list[GatewayRoutingGroupRouteSummary] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GatewayRoutingGroupList(BaseModel):
    items: list[GatewayRoutingGroupResponse]


class GatewayRoutingStrategyComparisonItem(BaseModel):
    routing_group_id: uuid.UUID | None
    alias: str
    group_name: str
    strategy_type: str
    total_requests: int
    cache_hit_rate: Decimal
    avg_latency_ms: Decimal | None
    error_rate: Decimal
    active_routes: int
    default_tags: list[str] = Field(default_factory=list)
    match_tags: list[str] = Field(default_factory=list)


class GatewayRoutingStrategyComparison(BaseModel):
    items: list[GatewayRoutingStrategyComparisonItem]


class GatewayRouteCreate(BaseModel):
    alias: str = Field(..., min_length=1, max_length=128, description="Model alias clients use")
    routing_group_id: uuid.UUID | None = None
    provider: str = Field(
        ...,
        pattern="^(openai|anthropic|ollama|vllm|local|groq|mistral|azure|bedrock|vertex|custom)$",
    )
    target_model: str = Field(..., min_length=1, max_length=128)
    base_url: str | None = None
    api_key_env_var: str | None = None
    priority: int = Field(10, ge=1, le=100)
    config: dict[str, Any] | None = None
    # Phase 30 runtime controls
    daily_cost_limit_usd: Decimal | None = Field(None, ge=0)
    monthly_cost_limit_usd: Decimal | None = Field(None, ge=0)
    pii_redaction_enabled: bool = False
    semantic_cache_enabled: bool = False
    context_compiler_enabled: bool = False
    context_compiler_config: dict[str, Any] | None = None
    intelligent_routing_enabled: bool = False
    routing_config: dict[str, Any] | None = None
    per_user_rpm_limit: int | None = Field(None, ge=1)
    fallback_config: dict[str, Any] | None = None
    required_tags: list[str] = Field(default_factory=list)
    excluded_tags: list[str] = Field(default_factory=list)
    retry_count: int = Field(1, ge=0, le=5)
    timeout_ms: int | None = Field(None, ge=1000, le=300000)
    cooldown_seconds: int = Field(0, ge=0, le=3600)
    region: str | None = None
    mirror_config: dict[str, Any] | None = None
    health_auto_disable: bool = True

    @field_validator("context_compiler_config")
    @classmethod
    def _compiler_config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return validate_context_compiler_config(value)


ROUTE_CONFIG_FIELDS = (
    "config",
    "context_compiler_config",
    "routing_config",
    "fallback_config",
    "mirror_config",
)


class GatewayRouteUpdate(BaseModel):
    """Partial route update. Only fields that are sent change.

    With ``merge_configs=true`` the dict configs (``config``, ``fallback_config``,
    ``routing_config``, ``context_compiler_config``, ``mirror_config``) are deep-merged
    into the stored value instead of replacing it; a key sent as ``null`` is removed.
    The dashboard always edits in merge mode, so keys it doesn't show survive (G-16).
    """

    merge_configs: bool = False
    alias: str | None = Field(None, min_length=1, max_length=128)
    routing_group_id: uuid.UUID | None = None
    target_model: str | None = None
    base_url: str | None = None
    api_key_env_var: str | None = None
    priority: int | None = Field(None, ge=1, le=100)
    is_active: bool | None = None
    config: dict[str, Any] | None = None
    # Phase 30 runtime controls
    daily_cost_limit_usd: Decimal | None = Field(None, ge=0)
    monthly_cost_limit_usd: Decimal | None = Field(None, ge=0)
    pii_redaction_enabled: bool | None = None
    semantic_cache_enabled: bool | None = None
    context_compiler_enabled: bool | None = None
    context_compiler_config: dict[str, Any] | None = None
    intelligent_routing_enabled: bool | None = None
    routing_config: dict[str, Any] | None = None
    per_user_rpm_limit: int | None = Field(None, ge=1)
    fallback_config: dict[str, Any] | None = None
    required_tags: list[str] | None = None
    excluded_tags: list[str] | None = None
    retry_count: int | None = Field(None, ge=0, le=5)
    timeout_ms: int | None = Field(None, ge=1000, le=300000)
    cooldown_seconds: int | None = Field(None, ge=0, le=3600)
    region: str | None = None
    mirror_config: dict[str, Any] | None = None
    health_auto_disable: bool | None = None

    @field_validator("context_compiler_config")
    @classmethod
    def _compiler_config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return validate_context_compiler_config(value, partial=True)


class GatewayRouteResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    routing_group_id: uuid.UUID | None = None
    alias: str
    routing_group_name: str | None = None
    provider: str
    target_model: str
    base_url: str | None
    api_key_env_var: str | None
    priority: int
    is_active: bool
    config: dict[str, Any] | None = None
    # Phase 30 runtime controls
    daily_cost_limit_usd: Decimal | None = None
    monthly_cost_limit_usd: Decimal | None = None
    pii_redaction_enabled: bool = False
    semantic_cache_enabled: bool = False
    context_compiler_enabled: bool = False
    context_compiler_config: dict[str, Any] | None = None
    intelligent_routing_enabled: bool = False
    routing_config: dict[str, Any] | None = None
    per_user_rpm_limit: int | None = None
    fallback_config: dict[str, Any] | None = None
    required_tags: list[str] = Field(default_factory=list)
    excluded_tags: list[str] = Field(default_factory=list)
    retry_count: int = 1
    timeout_ms: int | None = None
    cooldown_seconds: int = 0
    cooldown_until: datetime | None = None
    region: str | None = None
    mirror_config: dict[str, Any] | None = None
    health_auto_disable: bool = True
    last_health_check_at: datetime | None = None
    consecutive_health_failures: int = 0
    disabled_reason: str | None = None
    deployment_status: str = "unknown"
    health_summary: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class GatewayRouteList(BaseModel):
    items: list[GatewayRouteResponse]


class GatewayDeploymentHealthItem(BaseModel):
    route_id: uuid.UUID
    alias: str
    provider: str
    target_model: str
    deployment_status: str
    health_summary: str | None = None
    last_health_check_at: datetime | None = None
    consecutive_health_failures: int = 0


class GatewayDeploymentHealthList(BaseModel):
    items: list[GatewayDeploymentHealthItem]


# ── Completion request / response ──────────────────────────────────────────────


class GatewayMessage(BaseModel):
    """OpenAI-style chat message.

    Fields beyond ``role``/``content`` (``tool_calls``, ``tool_call_id``, ``name``, …)
    are kept and forwarded: strict providers such as OpenRouter reject a tool
    message without ``tool_call_id``.
    """

    model_config = ConfigDict(extra="allow")

    role: str
    # str for text; list for multimodal content parts. Assistant messages that only
    # carry tool_calls may omit content or send null — normalised to "".
    content: str | list[Any] = ""

    @field_validator("content", mode="before")
    @classmethod
    def _null_content_to_empty(cls, value: Any) -> Any:
        return "" if value is None else value


class GatewayCompletionRequest(BaseModel):
    model: str = Field(..., description="Alias or model name to route")
    messages: list[GatewayMessage]
    metadata: dict[str, Any] | None = None
    fallback_aliases: list[str] | None = None
    # Core sampling params
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    frequency_penalty: float | None = None
    presence_penalty: float | None = None
    # Determinism / output control
    seed: int | None = None
    stop: str | list[str] | None = None
    response_format: dict[str, Any] | None = None
    # Tool / function calling
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    # Gateway-specific
    stream: bool = False
    cache: bool = Field(True, description="Enable prompt cache lookup for this request")
    semantic_cache: bool = Field(
        False,
        description="Enable semantic (near-duplicate) cache lookup via semantic-cache-svc. "
        "Default off; fail-open (skipped if the service is unavailable).",
    )
    context_compiler: bool = Field(
        False,
        description="Run the Context Compiler on this request (dedup / Headroom compression / "
        "rerank / compaction) before routing. Default off; fail-open.",
    )
    intelligent_routing: bool = Field(
        False,
        description="Classify this request (complexity × risk) and route it to a model tier. "
        "Default off; fail-open to the requested alias.",
    )
    reasoning_effort: str | None = Field(
        None,
        description="Override reasoning effort (low|medium|high) passed to reasoning models.",
    )
    guardrails: list[str] | None = Field(
        None,
        description="Optional list of guardrail rule IDs to run. If omitted, all active guardrails run.",
    )
    # Prompt-ref resolution (review B-23): "name", "name@prod" or "name@3".
    prompt: str | None = Field(
        None,
        max_length=300,
        description="Managed prompt to prepend as the system message: 'name', 'name@prod' "
        "(environment) or 'name@3' (version).",
    )
    prompt_variables: dict[str, Any] | None = Field(
        None, description="Values for the prompt's {{variable}} placeholders."
    )


# ── Stats schema ───────────────────────────────────────────────────────────────


class GatewayRouteStats(BaseModel):
    route_id: uuid.UUID | None
    alias: str
    total_requests: int
    cache_hits: int
    cache_hit_rate: Decimal
    avg_latency_ms: Decimal | None
    error_count: int


class GatewayStats(BaseModel):
    total_requests: int
    cache_hits: int
    cache_hit_rate: Decimal
    avg_latency_ms: Decimal | None
    routes: list[GatewayRouteStats]


class GatewayRateLimitTier(BaseModel):
    key: str
    name: str
    description: str
    rpm: int
    endpoints: list[str]


class GatewayRateLimitOverview(BaseModel):
    tiers: list[GatewayRateLimitTier]
    route_rate_limited_count: int
    route_rate_limited_aliases: list[str]
    passthrough_rate_limited_count: int
    passthrough_rate_limited_slugs: list[str]
    budget_tier_rate_limited_count: int
    model_budget_rate_limited_count: int


# ── Request log schema ─────────────────────────────────────────────────────────


class GatewayRequestResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    route_id: uuid.UUID | None
    model_requested: str
    model_used: str | None
    cache_hit: bool
    input_tokens: int | None
    output_tokens: int | None
    latency_ms: int | None
    status: str
    decision_reason: str | None
    # Attribution persisted at request time (review G-19, O-12).
    run_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    workflow: str | None = None
    # Headroom compression (W4): recorded per request, not modelled. None on requests
    # recorded before Headroom, or when the stage did not run.
    headroom_status: str | None = None  # applied | skipped | failed_open
    headroom_reason: str | None = None
    headroom_mode: str | None = None  # cache | token | agent
    headroom_tokens_before: int | None = None
    headroom_tokens_after: int | None = None
    headroom_tokens_saved: int | None = None
    headroom_cost_saved_usd: Decimal | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class GatewayRequestDetail(GatewayRequestResponse):
    """One request, with the optimization config and decision trace it ran under."""

    config_fingerprint: dict[str, Any] | None = None
    segment_key: str | None = None


class GatewayRequestList(BaseModel):
    items: list[GatewayRequestResponse]
    total: int


class GatewayRuntimeAuthKeySnapshot(BaseModel):
    api_key_id: uuid.UUID
    workspace_id: uuid.UUID
    key_prefix: str
    key_hash: str
    name: str | None = None
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    is_session: bool = False
    is_active: bool = True
    ownership_type: str
    owner_reference: str | None = None
    budget_tier_id: uuid.UUID | None = None
    guardrail_config: dict[str, Any] = Field(default_factory=dict)


class GatewayRuntimeAuthSnapshot(BaseModel):
    mode: str
    api_keys: list[GatewayRuntimeAuthKeySnapshot] = Field(default_factory=list)


class GatewayRuntimeWorkspaceSnapshot(BaseModel):
    workspace_id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    status: str
    is_restricted: bool = False
    guardrail_bypass: bool = False


class GatewayRuntimeRoutingGroupSnapshot(BaseModel):
    routing_group_id: uuid.UUID
    workspace_id: uuid.UUID
    alias: str
    name: str
    description: str | None = None
    match_tags: list[str] = Field(default_factory=list)
    default_tags: list[str] = Field(default_factory=list)
    strategy_type: str
    strategy_config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime
    updated_at: datetime


class GatewayRuntimeRouteControlsSnapshot(BaseModel):
    daily_cost_limit_usd: Decimal | None = None
    monthly_cost_limit_usd: Decimal | None = None
    per_user_rpm_limit: int | None = None
    pii_redaction_enabled: bool = False


class GatewayRuntimeRouteSnapshot(BaseModel):
    route_id: uuid.UUID
    workspace_id: uuid.UUID
    routing_group_id: uuid.UUID | None = None
    alias: str
    provider: str
    target_model: str
    base_url: str | None = None
    api_key_env_var: str | None = None
    priority: int
    config: dict[str, Any] = Field(default_factory=dict)
    required_tags: list[str] = Field(default_factory=list)
    excluded_tags: list[str] = Field(default_factory=list)
    region: str | None = None
    retry_count: int
    timeout_ms: int | None = None
    cooldown_seconds: int
    cooldown_until: datetime | None = None
    mirror_config: dict[str, Any] = Field(default_factory=dict)
    fallback_config: dict[str, Any] = Field(default_factory=dict)
    semantic_cache_enabled: bool = False
    context_compiler_enabled: bool = False
    context_compiler_config: dict[str, Any] = Field(default_factory=dict)
    intelligent_routing_enabled: bool = False
    routing_config: dict[str, Any] = Field(default_factory=dict)
    health_auto_disable: bool = True
    deployment_status: str
    health_summary: str | None = None
    runtime_controls: GatewayRuntimeRouteControlsSnapshot
    created_at: datetime
    last_health_check_at: datetime | None = None


class GatewayRuntimePolicySnapshot(BaseModel):
    policy_id: uuid.UUID
    workspace_id: uuid.UUID
    alias: str
    policy_type: str
    config: dict[str, Any] = Field(default_factory=dict)
    is_active: bool
    created_at: datetime
    updated_at: datetime


class GatewayRuntimeSnapshotResponse(BaseModel):
    version: str
    published_at: datetime
    last_config_change_at: datetime
    workspace: GatewayRuntimeWorkspaceSnapshot
    auth: GatewayRuntimeAuthSnapshot
    routing_groups: list[GatewayRuntimeRoutingGroupSnapshot] = Field(default_factory=list)
    routes: list[GatewayRuntimeRouteSnapshot] = Field(default_factory=list)
    routing_policies: list[GatewayRuntimePolicySnapshot] = Field(default_factory=list)


class GatewayRuntimeEvent(BaseModel):
    event_type: str
    request_id: uuid.UUID | None = None
    workspace_id: uuid.UUID
    route_id: uuid.UUID | None = None
    model_requested: str | None = None
    model_used: str | None = None
    provider: str | None = None
    status: str | None = None
    decision_reason: str | None = None
    cache_hit: bool | None = None
    semantic_cache_hit: bool | None = None
    stream: bool | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost_usd: Decimal | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    action: str | None = None
    source: str | None = None
    policy_version: int | None = None
    detail: dict[str, Any] | None = None
    deployment_status: str | None = None
    consecutive_failures: int | None = Field(default=None, ge=0)
    health_summary: str | None = None


class GatewayRuntimeEventBatchRequest(BaseModel):
    workspace_id: uuid.UUID
    source_service: str = "runledger-gateway-rs"
    events: list[GatewayRuntimeEvent] = Field(default_factory=list)


class GatewayRuntimeEventBatchResponse(BaseModel):
    accepted: int


class GatewayRuntimeApiKeyResolveRequest(BaseModel):
    raw_key: str = Field(..., min_length=1)
    # Scope the caller requires (e.g. "mcp" for the MCP gateway); 403 if the key lacks it.
    required_scope: str | None = None


class GatewayRuntimeApiKeyResolveResponse(BaseModel):
    api_key_id: uuid.UUID | None = None
    workspace_id: uuid.UUID
    tenant_id: uuid.UUID
    auth_mode: str = "api_key"
    key_prefix: str
    ownership_type: str
    owner_reference: str | None = None
    budget_tier_id: uuid.UUID | None = None
    guardrail_config: dict[str, Any] = Field(default_factory=dict)
    scopes: list[str] = Field(default_factory=list)


class GatewayRuntimeExecutionStep(BaseModel):
    route_id: uuid.UUID
    alias: str
    provider: str
    target_model: str
    execution_mode: str = "direct_http"
    base_url: str | None = None
    api_key_env_var: str | None = None
    priority: int
    timeout_ms: int | None = None
    retry_count: int = 0
    region: str | None = None
    deployment_status: str = "unknown"
    trigger: str = "primary"
    required_error_triggers: list[str] = Field(default_factory=list)
    decision_reason: str | None = None
    request_method: str = "POST"
    request_url: str | None = None
    request_headers: dict[str, str] = Field(default_factory=dict)
    request_body: dict[str, Any] = Field(default_factory=dict)
    # Mirror (shadow) sample rate for this route, 0–1; gateway-rs samples and fires the
    # mirror in the background after the response (review G-12).
    mirror_sample_pct: float = 0.0


class GatewayRuntimePreflightRequest(BaseModel):
    raw_key: str = Field(..., min_length=1)
    body: GatewayCompletionRequest
    end_user_id: str | None = None
    tags_header: str | None = None
    region_header: str | None = None
    # X-RunLedger-Headroom: off | cache | token | agent (per-request Headroom override).
    headroom_header: str | None = None
    timeout_ms: int | None = Field(default=None, ge=1000, le=300000)
    completion_timeout_ms: int | None = Field(default=None, ge=1000, le=300000)
    stream_timeout_ms: int | None = Field(default=None, ge=1000, le=300000)
    client_ip: str | None = None


class GatewayRuntimeSpendStep(BaseModel):
    """Price of one execution step's route (USD per million tokens), and the pending
    spend hashes of the budgets a call it serves counts against."""

    input_per_1m: Decimal | None = None
    output_per_1m: Decimal | None = None
    budget_keys: list[str] = Field(default_factory=list)


class GatewayRuntimeSpendPlan(BaseModel):
    """What gateway-rs adds to the Redis budget counters when it queues a finalize
    (W5-D): per execution step (keyed by route id) the route's price and the pending
    spend hashes of every budget a call served by that route counts against."""

    steps: dict[str, GatewayRuntimeSpendStep] = Field(default_factory=dict)


class GatewayRuntimePreflightResponse(BaseModel):
    api_key_id: uuid.UUID | None = None
    workspace_id: uuid.UUID
    tenant_id: uuid.UUID
    auth_mode: str = "api_key"
    model_requested: str
    route_alias: str
    preferred_region: str | None = None
    request_tags: list[str] = Field(default_factory=list)
    missing_metadata: list[str] = Field(default_factory=list)
    cache_hit_kind: str | None = None
    cached_response: dict[str, Any] | None = None
    # Echoed back by the gateway on finalize so lookup and store use the same key/scope.
    cache_key: str | None = None
    semantic_scope: str | None = None
    prepared_messages: list[dict[str, Any]] = Field(default_factory=list)
    effective_tools: list[dict[str, Any]] | None = None
    effective_reasoning_effort: str | None = None
    compiler_enabled: bool = False
    compiler_config: dict[str, Any] | None = None
    semantic_cache_enabled: bool = False
    guardrails_enabled: bool = True
    ir_decision: dict[str, Any] | None = None
    decision_reason: str | None = None
    execution_steps: list[GatewayRuntimeExecutionStep] = Field(default_factory=list)
    # Minted by preflight and echoed by the gateway on finalize / runtime events, so the
    # request row, its guardrail events and its run share one id (review G-19).
    request_id: uuid.UUID | None = None
    # Structured "why": route, cache, budget, guardrail, prompt. Stored on the run and
    # summarised in the X-RunLedger-Decision response header (ENH).
    decision: dict[str, Any] = Field(default_factory=dict)
    decision_header: str | None = None
    # The client asked for a stream, but a rule can only be enforced on the full answer
    # (post-call guardrails, an argument-only tool block). The execution steps are built
    # non-streamed; the gateway finalizes first and then sends the allowed answer as
    # server-sent events (Wave 3.5 item 10).
    buffer_stream: bool = False
    buffer_stream_reason: str | None = None
    # Async write path (W5-D): the Redis counter keys this request's spend is added to
    # while its durable record is queued. ``None`` when the workspace has no budgets.
    spend_plan: GatewayRuntimeSpendPlan | None = None
    # Whether finalize can still change the answer, so gateway-rs must await it (W5-D):
    # response guardrails (post_call / during_call) are active, or tool policies exist
    # and the answer carries tool calls. Otherwise the finalize is queued.
    post_call_checks: bool = True
    tool_call_rules: bool = True


class GatewayRuntimeFinalizeRequest(BaseModel):
    workspace_id: uuid.UUID
    route_id: uuid.UUID
    api_key_id: uuid.UUID | None = None
    model_requested: str
    prepared_messages: list[dict[str, Any]] = Field(default_factory=list)
    response_json: dict[str, Any]
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    request_tags: list[str] = Field(default_factory=list)
    latency_ms: int | None = Field(default=None, ge=0)
    total_wall_ms: int | None = Field(default=None, ge=0)
    decision_reason: str | None = None
    end_user_id: str | None = None
    cache: bool = True
    semantic_cache_enabled: bool = False
    guardrails_enabled: bool = True
    compiler_enabled: bool = False
    compiler_config: dict[str, Any] | None = None
    ir_decision: dict[str, Any] | None = None
    cache_key: str | None = Field(default=None, max_length=64)
    semantic_scope: str | None = Field(default=None, max_length=256)
    request_id: uuid.UUID | None = None
    decision: dict[str, Any] | None = None
    # Idempotency key of this write (W5-D). The same id may arrive more than once (a
    # redelivered stream entry, or a sync fallback after an XADD whose reply was lost);
    # it is recorded once. Older gateways send none and are not deduplicated.
    event_id: uuid.UUID | None = None
    # How the write reached the API: "stream" (the async writer), "sync" (the gateway
    # chose the synchronous call: post-call rules, write stream off) or "sync_fallback"
    # (the write stream was unavailable). Shown on the System Status page.
    write_source: str | None = Field(default=None, max_length=16)


class GatewayRuntimeFinalizeResponse(BaseModel):
    ok: bool = True


class GatewayRuntimeProviderExecuteRequest(BaseModel):
    route_id: uuid.UUID
    request_body: dict[str, Any] = Field(default_factory=dict)
    stream: bool = False
    timeout_ms: int | None = Field(default=None, ge=1000, le=300000)


class GatewayRuntimeRouteResultRequest(BaseModel):
    route_id: uuid.UUID
    success: bool
    transient: bool = False
    error_detail: str | None = None
    # When the gateway saw the result (epoch ms). A queued success older than the
    # route's last recorded failure is stale and is not applied (W5-D).
    at_ms: int | None = None


class GatewayRuntimeMirrorRequest(BaseModel):
    workspace_id: uuid.UUID
    route_id: uuid.UUID
    model_requested: str
    request_body: dict[str, Any] = Field(default_factory=dict)
    response_json: dict[str, Any]
    request_tags: list[str] = Field(default_factory=list)
    preferred_region: str | None = None
    # Set by gateway-rs, which samples before calling and doesn't wait for the answer;
    # older gateways leave it False and the API samples (review G-12).
    sampled: bool = False
    api_key_id: uuid.UUID | None = None
    end_user_id: str | None = None
    request_metadata: dict[str, Any] = Field(default_factory=dict)
    request_id: uuid.UUID | None = None
    # Idempotency key (W5-D): the shadow call is recorded once per event.
    event_id: uuid.UUID | None = None


class GatewayPassThroughEndpointCreate(BaseModel):
    # Lower-case letters, digits, '-' and '_' only; reserved names and UUID-shaped slugs
    # are refused so /passthrough/{slug} can't shadow the management routes (G-24).
    slug: str = Field(..., min_length=1, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    path_prefix: str = "/"
    upstream_base_url: str
    auth_type: str | None = None
    auth_config: dict[str, Any] = Field(default_factory=dict)
    header_config: dict[str, Any] = Field(default_factory=dict)
    default_query: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int = Field(30000, ge=1000, le=300000)
    rate_limit_rpm: int | None = Field(None, ge=1)
    cost_per_call_usd: Decimal | None = Field(None, ge=0)
    is_active: bool = True


class GatewayPassThroughEndpointUpdate(BaseModel):
    path_prefix: str | None = None
    upstream_base_url: str | None = None
    auth_type: str | None = None
    auth_config: dict[str, Any] | None = None
    header_config: dict[str, Any] | None = None
    default_query: dict[str, Any] | None = None
    timeout_ms: int | None = Field(None, ge=1000, le=300000)
    rate_limit_rpm: int | None = Field(None, ge=1)
    cost_per_call_usd: Decimal | None = Field(None, ge=0)
    is_active: bool | None = None


class GatewayPassThroughEndpointResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    slug: str
    path_prefix: str
    upstream_base_url: str
    auth_type: str | None = None
    auth_config: dict[str, Any] = Field(default_factory=dict)
    header_config: dict[str, Any] = Field(default_factory=dict)
    default_query: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int
    rate_limit_rpm: int | None = None
    cost_per_call_usd: Decimal | None = None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}

    # Write-only secrets (review G-05): stored values come back as the mask.
    @field_validator("auth_config", "header_config", mode="before")
    @classmethod
    def _mask_secrets(cls, value: Any) -> Any:
        from runledger_api.core.secrets import mask_config  # noqa: PLC0415

        return mask_config(value) if isinstance(value, dict) else (value or {})


class GatewayPassThroughEndpointList(BaseModel):
    items: list[GatewayPassThroughEndpointResponse]


class GatewayPassThroughTestRequest(BaseModel):
    method: str = Field("GET", min_length=3, max_length=16)
    path: str | None = None
    query: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    body_json: dict[str, Any] | None = None


class GatewayPassThroughTestResponse(BaseModel):
    ok: bool
    status_code: int
    latency_ms: int
    target_url: str
    response_preview: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)


class GatewayPassThroughEndpointStats(BaseModel):
    endpoint_id: uuid.UUID
    slug: str
    total_requests: int
    success_count: int
    error_count: int
    avg_latency_ms: Decimal | None = None
    p50_latency_ms: Decimal | None = None
    p95_latency_ms: Decimal | None = None
    p99_latency_ms: Decimal | None = None
    last_hour_requests: int
    rate_limit_rpm: int | None = None
    rate_limit_utilization_pct: Decimal | None = None
    estimated_total_cost_usd: Decimal | None = None
    estimated_24h_cost_usd: Decimal | None = None


class GatewayPassThroughEndpointStatsList(BaseModel):
    items: list[GatewayPassThroughEndpointStats]


class GatewayBenchmarkComparisonItem(BaseModel):
    alias: str
    request_count: int
    throughput_rpm: Decimal
    p50_gateway_overhead_ms: Decimal | None = None
    p95_gateway_overhead_ms: Decimal | None = None
    p99_gateway_overhead_ms: Decimal | None = None
    avg_provider_latency_ms: Decimal | None = None
    avg_end_to_end_latency_ms: Decimal | None = None
    avg_gateway_overhead_ms: Decimal | None = None
    overhead_vs_provider_pct: Decimal | None = None


class GatewayBenchmarkComparisonList(BaseModel):
    items: list[GatewayBenchmarkComparisonItem]


# ── Routing policy schemas ─────────────────────────────────────────────────────

VALID_POLICY_TYPES = {
    "manual",
    "cost_optimized",
    "latency_optimized",
    "quality_optimized",
    "weighted",
    "canary",
    "ab_test",
    "budget_aware",
    "complexity_based",
    "outcome_optimized",
}


class RoutingPolicyCreate(BaseModel):
    alias: str = Field(..., min_length=1, max_length=128)
    policy_type: str = Field("manual", description="Strategy for route selection")
    config: dict[str, Any] = Field(default_factory=dict)

    def model_post_init(self, __context: Any) -> None:  # noqa: ANN401
        if self.policy_type not in VALID_POLICY_TYPES:
            raise ValueError(f"policy_type must be one of {sorted(VALID_POLICY_TYPES)}")


class RoutingPolicyUpdate(BaseModel):
    policy_type: str | None = None
    config: dict[str, Any] | None = None
    is_active: bool | None = None

    @field_validator("policy_type")
    @classmethod
    def _valid_policy_type(cls, value: str | None) -> str | None:
        # Same rule as create (review G-13): an unknown strategy is refused, not stored.
        if value is not None and value not in VALID_POLICY_TYPES:
            raise ValueError(f"policy_type must be one of {sorted(VALID_POLICY_TYPES)}")
        return value


class RoutingPolicyResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    alias: str
    policy_type: str
    config: dict[str, Any]
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class RoutingPolicyList(BaseModel):
    items: list[RoutingPolicyResponse]


class RoutingPolicyVariantMetrics(BaseModel):
    route_id: uuid.UUID
    label: str
    allocation_pct: Decimal
    total_requests: int
    success_rate: Decimal
    error_rate: Decimal
    avg_latency_ms: Decimal | None = None
    avg_input_tokens: Decimal | None = None
    avg_output_tokens: Decimal | None = None


class RoutingPolicyAnalysisResponse(BaseModel):
    policy_id: uuid.UUID
    alias: str
    policy_type: str
    winner_route_id: uuid.UUID | None = None
    winner_label: str | None = None
    confidence: str = "insufficient_data"
    significance_p_value: Decimal | None = None
    auto_promoted: bool = False
    summary: str
    variants: list[RoutingPolicyVariantMetrics]


class RoutingPolicyPromotionRequest(BaseModel):
    route_id: uuid.UUID | None = None


class RoutingPolicyActionResponse(BaseModel):
    policy_id: uuid.UUID
    policy_type: str
    summary: str
    config: dict[str, Any]


# ── Route test / change preview (ENH) ──────────────────────────────────────────


class GatewayRoutePreviewRequest(BaseModel):
    """Dry-run a request against the routing table. No provider is called."""

    model: str = Field(..., min_length=1, max_length=128, description="Alias the client sends")
    prompt: str = Field("Hello", max_length=20000)
    tags: list[str] = Field(default_factory=list)
    region: str | None = None
    expected_output_tokens: int = Field(256, ge=0, le=200000)
    # Headroom preview (W4-C): run the sample through the context compiler with the
    # chosen route's config, or with this Headroom config in its place (unsaved edits).
    include_headroom: bool = False
    headroom: dict[str, Any] | None = Field(
        None, description="context_compiler_config.headroom to preview instead of the route's"
    )


class GatewayRouteHeadroomPreview(BaseModel):
    """What the Headroom stage did to the sample: the decision's ``headroom`` object plus
    the token counts before and after the compiler."""

    status: str  # applied | skipped | failed_open
    mode: str | None = None
    reason: str | None = None
    tokens_before: int | None = None
    tokens_after: int | None = None
    tokens_saved: int = 0
    cost_saved_usd: Decimal | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class GatewayRoutePreviewCandidate(BaseModel):
    route_id: uuid.UUID
    provider: str
    target_model: str
    priority: int
    region: str | None = None
    selected: bool = False
    est_cost_usd: Decimal | None = None
    p50_latency_ms: Decimal | None = None
    p95_latency_ms: Decimal | None = None
    sample_size: int = 0
    note: str | None = None


class GatewayRoutePreviewResponse(BaseModel):
    alias: str
    decision_reason: str
    policy_type: str | None = None
    selected_route_id: uuid.UUID | None = None
    est_input_tokens: int
    est_output_tokens: int
    est_cost_usd: Decimal | None = None
    p50_latency_ms: Decimal | None = None
    fallback_aliases: list[str] = Field(default_factory=list)
    candidates: list[GatewayRoutePreviewCandidate]
    warnings: list[str] = Field(default_factory=list)
    headroom: GatewayRouteHeadroomPreview | None = None


class GatewayRouteFieldChange(BaseModel):
    field: str
    before: Any = None
    after: Any = None


class GatewayRouteChangePreview(BaseModel):
    """What a ``PUT /gateway/routes/{id}`` with this body would change, without saving."""

    route_id: uuid.UUID
    changes: list[GatewayRouteFieldChange]
    warnings: list[str] = Field(default_factory=list)


# ── Role matrix (review G-17) ───────────────────────────────────────────────────


class GatewayRoleMatrixResponse(BaseModel):
    levels: list[str]
    matrix: dict[str, dict[str, str]]
    caller_level: str
    capabilities: dict[str, dict[str, bool]]
