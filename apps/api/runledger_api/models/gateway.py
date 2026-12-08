"""
ORM models for the Model Gateway: routes, routing policies, request log, and prompt cache.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from runledger_api.core.db import Base
from runledger_api.core.secrets import EncryptedSecretsJSON


class GatewayRoutingGroup(Base):
    """
    Logical route grouping for an alias.

    Groups let operators keep separate tag entry points, default tag behavior,
    and strategy state for different slices of traffic under the same alias.
    """

    __tablename__ = "gateway_routing_groups"
    __table_args__ = (
        sa.Index("ix_gateway_routing_groups_workspace", "workspace_id", "alias", "name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    alias: Mapped[str] = mapped_column(sa.Text, nullable=False)
    name: Mapped[str] = mapped_column(sa.String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    match_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'")
    )
    default_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'")
    )
    strategy_type: Mapped[str] = mapped_column(
        sa.String(32), nullable=False, server_default="manual"
    )
    strategy_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )


class GatewayRoute(Base):
    """
    A configured provider route that the gateway can forward requests to.

    alias        — model name clients send (e.g. "gpt-4o")
    provider     — provider slug (e.g. "openai", "anthropic", "ollama")
    target_model — actual model name sent to the provider
    base_url     — provider API base URL (override for custom/Ollama endpoints)
    api_key_env_var — env var name holding the API key (e.g. "OPENAI_API_KEY")
    priority     — lower number = higher priority (tried first)
    is_active    — soft-disable without deletion
    """

    __tablename__ = "gateway_routes"
    __table_args__ = (sa.Index("ix_gateway_routes_workspace", "workspace_id", "alias", "priority"),)

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    routing_group_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("gateway_routing_groups.id", ondelete="SET NULL"),
        nullable=True,
    )
    alias: Mapped[str] = mapped_column(sa.Text, nullable=False)
    provider: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    target_model: Mapped[str] = mapped_column(sa.Text, nullable=False)
    base_url: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    api_key_env_var: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    priority: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="10")
    config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    # ── Phase 30: Runtime controls ─────────────────────────────────────────────
    daily_cost_limit_usd: Mapped[Decimal | None] = mapped_column(sa.NUMERIC(12, 4), nullable=True)
    monthly_cost_limit_usd: Mapped[Decimal | None] = mapped_column(sa.NUMERIC(12, 4), nullable=True)
    pii_redaction_enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    # When enabled, requests to this alias also consult the semantic (near-duplicate) cache.
    semantic_cache_enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    # When enabled, the Context Compiler shrinks the request before routing.
    context_compiler_enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    # Compiler settings: model, reranker_model, token_threshold, token_budget, stages{}.
    context_compiler_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # When enabled, requests to this alias are classified and routed to a model tier.
    intelligent_routing_enabled: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    # Router settings: classifier_mode, llm_model, tiers{}, matrix{}, risk_keywords[], on_failure, ...
    routing_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    per_user_rpm_limit: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    fallback_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    required_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'")
    )
    excluded_tags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'[]'")
    )
    retry_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="1")
    timeout_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    cooldown_seconds: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    cooldown_until: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    region: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    mirror_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    health_auto_disable: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    last_health_check_at: Mapped[datetime | None] = mapped_column(
        sa.TIMESTAMP(timezone=True), nullable=True
    )
    consecutive_health_failures: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default="0"
    )
    disabled_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )

    @property
    def deployment_status(self) -> str:
        if self.cooldown_until is not None and self.cooldown_until > datetime.now(UTC):
            return "degraded"
        if not self.is_active and self.disabled_reason:
            return "down"
        if self.consecutive_health_failures >= 3:
            return "down"
        if self.consecutive_health_failures > 0:
            return "degraded"
        if self.last_health_check_at is not None:
            return "healthy"
        return "unknown"

    @property
    def health_summary(self) -> str | None:
        if self.disabled_reason:
            return self.disabled_reason
        if self.cooldown_until is not None and self.cooldown_until > datetime.now(UTC):
            return f"Cooldown until {self.cooldown_until.isoformat()}"
        if self.consecutive_health_failures >= 3:
            return f"{self.consecutive_health_failures} consecutive health failures"
        if self.consecutive_health_failures > 0:
            return f"{self.consecutive_health_failures} recent health failures"
        if self.last_health_check_at is not None:
            return f"Last checked {self.last_health_check_at.isoformat()}"
        return None


class GatewayRequest(Base):
    """
    Log entry for each request forwarded through the gateway.

    status values: success | error | cache_hit | blocked (post-call guardrail)
    """

    __tablename__ = "gateway_requests"
    __table_args__ = (
        sa.Index("ix_gateway_requests_workspace", "workspace_id", "created_at"),
        sa.Index("ix_gateway_requests_route", "route_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    route_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("gateway_routes.id", ondelete="SET NULL"),
        nullable=True,
    )
    model_requested: Mapped[str] = mapped_column(sa.Text, nullable=False)
    model_used: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    cache_hit: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("false")
    )
    input_tokens: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    status: Mapped[str] = mapped_column(sa.String(16), nullable=False, server_default="success")
    decision_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    # Phase 7: the optimization config this request ran under (model/tier + which stages
    # were on + compression rate + cache/routing), so the flywheel can learn per-config cost.
    config_fingerprint: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Coarse segment label captured at request time (e.g. router task_class); the flywheel
    # can also segment by outcome_type (joined) or alias.
    segment_key: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    # Attribution (review G-19, O-12): the run this call recorded, the calling key and
    # the workflow / feature tag, persisted so nothing has to be matched by time window.
    run_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    workflow: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    # Headroom compression (W4-A): what the compiler's headroom stage did to this
    # request, and the input tokens / dollars it saved at the serving route's price.
    headroom_status: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    headroom_reason: Mapped[str | None] = mapped_column(sa.Text, nullable=True)
    headroom_mode: Mapped[str | None] = mapped_column(sa.String(16), nullable=True)
    headroom_tokens_before: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    headroom_tokens_after: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    headroom_tokens_saved: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    headroom_cost_saved_usd: Mapped[Decimal | None] = mapped_column(
        sa.Numeric(18, 8), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )


class RoutingPolicy(Base):
    """
    A routing policy that governs how the gateway selects routes for a given alias.

    policy_type values:
      manual            — priority order (default, existing behaviour)
      cost_optimized    — cheapest route above a quality floor
      latency_optimized — lowest p95 latency from recent gateway_requests
      quality_optimized — highest avg score from score_events
      weighted          — weighted random split across routes
      canary            — send X% to a canary route, rest via priority
      budget_aware      — downgrade to cheaper alias when budget threshold hit
      complexity_based  — branch to different alias based on input token count

    config keys (by type):
      cost_optimized:    quality_floor (0–1), lookback_days
      latency_optimized: max_p95_ms, quality_floor, lookback_hours
      quality_optimized: metric ("quality"|"relevance"), lookback_days
      weighted:          weights {route_id: float, ...}
      canary:            canary_route_id, canary_pct (0–1)
      budget_aware:      budget_id, threshold_pct (0–1), fallback_alias
      complexity_based:  token_threshold, simple_alias, complex_alias
    """

    __tablename__ = "routing_policies"
    __table_args__ = (
        sa.UniqueConstraint("workspace_id", "alias", name="uq_routing_policies_workspace_alias"),
        sa.Index("ix_routing_policies_workspace", "workspace_id", "alias"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    alias: Mapped[str] = mapped_column(sa.Text, nullable=False)
    policy_type: Mapped[str] = mapped_column(sa.String(32), nullable=False, server_default="manual")
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'")
    )
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )


class PromptCache(Base):
    """
    SHA-256 keyed cache of provider responses for identical prompts.

    cache_key    — SHA-256 of (model + messages JSON, sorted)
    hit_count    — incremented on each cache hit
    expires_at   — TTL; worker can prune expired rows
    """

    __tablename__ = "prompt_cache"
    __table_args__ = (
        sa.UniqueConstraint("workspace_id", "cache_key", name="uq_prompt_cache_key"),
        sa.Index("ix_prompt_cache_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    cache_key: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    model: Mapped[str] = mapped_column(sa.Text, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    hit_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=True)


class GatewayPassThroughEndpoint(Base):
    __tablename__ = "gateway_passthrough_endpoints"
    __table_args__ = (
        sa.UniqueConstraint("workspace_id", "slug", name="uq_gateway_passthrough_workspace_slug"),
        sa.Index("ix_gateway_passthrough_workspace", "workspace_id", "slug"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False, index=True
    )
    slug: Mapped[str] = mapped_column(sa.String(80), nullable=False)
    path_prefix: Mapped[str] = mapped_column(
        sa.Text, nullable=False, server_default=sa.text("'/''")
    )
    upstream_base_url: Mapped[str] = mapped_column(sa.Text, nullable=False)
    auth_type: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    # Secret values are encrypted at rest (review G-05).
    auth_config: Mapped[dict[str, Any]] = mapped_column(
        EncryptedSecretsJSON, nullable=False, server_default=sa.text("'{}'")
    )
    header_config: Mapped[dict[str, Any]] = mapped_column(
        EncryptedSecretsJSON, nullable=False, server_default=sa.text("'{}'")
    )
    default_query: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=sa.text("'{}'")
    )
    timeout_ms: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="30000")
    rate_limit_rpm: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    cost_per_call_usd: Mapped[Decimal | None] = mapped_column(sa.NUMERIC(12, 6), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        sa.Boolean, nullable=False, server_default=sa.text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )


class GatewayWriteEvent(Base):
    """A gateway write (finalize, mirror) already recorded: the idempotency key of the
    async write path (W5-D).

    gateway-rs gives every finalize and mirror an ``event_id``. The writer inserts it here
    in the same transaction as the run, request row and budget spend, so a redelivered
    stream entry, or a sync fallback after an XADD whose reply was lost, is recorded once.
    ``source`` says how the write arrived (stream | sync | sync_fallback); the System
    Status page counts sync fallbacks from it. Rows are pruned after
    ``GATEWAY_WRITE_EVENT_RETENTION_DAYS``, long after any redelivery.
    """

    __tablename__ = "gateway_write_events"
    __table_args__ = (
        sa.Index("ix_gateway_write_events_created", "created_at"),
        sa.Index("ix_gateway_write_events_source", "source", "created_at"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    source: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    request_id: Mapped[uuid.UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )
