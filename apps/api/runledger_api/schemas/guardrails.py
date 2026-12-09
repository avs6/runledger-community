"""Pydantic schemas for guardrails, content safety, and policy engine."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

GuardrailMode = Literal["pre_call", "post_call", "during_call", "both"]
GuardrailRuleType = Literal["custom", "template", "builtin_filter", "partner"]
GuardrailStatus = Literal["active", "disabled", "draft"]
GuardrailSeverity = Literal["off", "low", "medium", "high", "strict"]
GuardrailDecision = Literal["allow", "block", "modify"]
PartnerProvider = Literal[
    "presidio",
    "bedrock",
    "lakera",
    "openai_moderation",
    "google_model_armor",
    "guardrails_ai",
    "prompt_security",
    "lasso",
]
FallbackAction = Literal["allow", "block"]


# ── Guardrail Rules ──────────────────────────────────────────────────────────


class GuardrailRuleCreate(BaseModel):
    name: str = Field(..., max_length=200)
    description: str | None = Field(None, max_length=2000)
    mode: GuardrailMode = "pre_call"
    rule_type: GuardrailRuleType = "custom"
    logic: str | None = Field(
        None,
        description=(
            "Guardrail-language logic (a safe Python subset run by RunLedger's own "
            "interpreter; no exec). Inputs: texts, images, tools, tool_calls, "
            "structured_messages, model, user_id, end_user_id, metadata. Set result to "
            "allow(), block(reason) or modify(texts=[], images=[], tool_calls=[]). "
            "Unsupported constructs are rejected with 422."
        ),
    )
    config: dict[str, Any] = Field(default_factory=dict)
    severity: GuardrailSeverity = "medium"
    priority: int = Field(100, ge=0, le=10000)
    status: GuardrailStatus = "active"
    template_id: str | None = None
    skip_system_messages: bool = False


class GuardrailRuleUpdate(BaseModel):
    name: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    mode: GuardrailMode | None = None
    logic: str | None = None
    config: dict[str, Any] | None = None
    severity: GuardrailSeverity | None = None
    priority: int | None = Field(None, ge=0, le=10000)
    status: GuardrailStatus | None = None
    skip_system_messages: bool | None = None


class GuardrailRuleResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    description: str | None
    mode: str
    rule_type: str
    logic: str | None
    config: dict[str, Any]
    severity: str
    priority: int
    status: str
    template_id: str | None
    skip_system_messages: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GuardrailRuleList(BaseModel):
    items: list[GuardrailRuleResponse]
    total: int


# ── Guardrail Test ───────────────────────────────────────────────────────────


class GuardrailTestInput(BaseModel):
    texts: list[str] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    tools: list[dict[str, Any]] = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    structured_messages: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = None
    user_id: str | None = None
    team_id: str | None = None
    end_user_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class GuardrailTestResult(BaseModel):
    guardrail_id: uuid.UUID
    guardrail_name: str
    decision: str
    reason: str | None = None
    latency_ms: float
    modified_texts: list[str] | None = None
    modified_images: list[str] | None = None
    modified_tool_calls: list[dict[str, Any]] | None = None
    error: str | None = None


class GuardrailTestResponse(BaseModel):
    results: list[GuardrailTestResult]
    overall_decision: str
    total_latency_ms: float


# ── Guardrail Events (monitoring) ────────────────────────────────────────────


class GuardrailEventResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    guardrail_rule_id: uuid.UUID
    guardrail_name: str
    mode: str
    decision: str
    reason: str | None
    latency_ms: float
    request_metadata: dict[str, Any]
    gateway_request_id: uuid.UUID | None
    model: str | None = None
    user_id: str | None = None
    error: str | None = None
    is_false_positive: bool = False
    feedback_reason: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class GuardrailEventList(BaseModel):
    items: list[GuardrailEventResponse]
    total: int
    # Counts per decision across every event matching the filters, not just this page
    # (review G-22).
    decision_counts: dict[str, int] = Field(default_factory=dict)


class GuardrailStats(BaseModel):
    total_evaluations: int
    total_blocks: int
    total_modifications: int
    total_allows: int
    total_errors: int = 0
    block_rate: float
    false_positive_rate: float = 0.0
    avg_latency_ms: float
    total_latency_overhead_ms: float = 0.0
    top_triggered: list[dict[str, Any]]
    by_decision: dict[str, int]
    by_model: list[dict[str, Any]] = []
    by_user: list[dict[str, Any]] = []
    by_guardrail: list[dict[str, Any]] = []


# ── Partner Guardrails ───────────────────────────────────────────────────────


class PartnerGuardrailCreate(BaseModel):
    provider: PartnerProvider
    name: str = Field(..., max_length=200)
    mode: GuardrailMode = "pre_call"
    endpoint_url: str | None = None
    credentials: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    timeout_ms: int = Field(2000, ge=100, le=30000)
    fallback_action: FallbackAction = "allow"
    priority: int = Field(200, ge=0, le=10000)


class PartnerGuardrailUpdate(BaseModel):
    """Partial update. ``credentials`` merges into the stored map (review G-06): a key
    left out, or sent empty or null, keeps its stored value. Set
    ``replace_credentials=true`` to replace the whole map instead."""

    name: str | None = Field(None, max_length=200)
    mode: GuardrailMode | None = None
    endpoint_url: str | None = None
    credentials: dict[str, Any] | None = None
    replace_credentials: bool = False
    config: dict[str, Any] | None = None
    timeout_ms: int | None = Field(None, ge=100, le=30000)
    fallback_action: FallbackAction | None = None
    priority: int | None = Field(None, ge=0, le=10000)
    status: Literal["active", "disabled"] | None = None


class PartnerGuardrailResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    provider: str
    name: str
    mode: str
    endpoint_url: str | None
    config: dict[str, Any]
    # Names of the stored credential fields; values are never returned.
    credential_keys: list[str] = Field(default_factory=list)
    # Whether the gateway calls this provider while a request runs (Wave 5.5 #15).
    enforced: bool = False
    # What the last health check found (set only by POST /partners/{id}/health).
    health_detail: str | None = None
    timeout_ms: int
    fallback_action: str
    priority: int
    status: str
    last_health_check: datetime | None
    health_status: str | None
    total_calls: int
    total_cost_usd: float
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @model_validator(mode="before")
    @classmethod
    def _credential_names(cls, data: Any) -> Any:
        creds = (
            data.get("credentials")
            if isinstance(data, dict)
            else getattr(data, "credentials", None)
        )
        from runledger_api.services.partner_guardrails import is_enforced  # noqa: PLC0415

        keys = sorted(k for k, v in (creds or {}).items() if v not in (None, ""))
        provider = data.get("provider") if isinstance(data, dict) else getattr(data, "provider", "")
        derived = {"credential_keys": keys, "enforced": is_enforced(str(provider or ""))}
        if isinstance(data, dict):
            return {**data, **derived}
        return {
            **{f: getattr(data, f, None) for f in cls.model_fields if f not in derived},
            **derived,
        }


class PartnerGuardrailList(BaseModel):
    items: list[PartnerGuardrailResponse]
    total: int


# ── Guardrail Test Cases ─────────────────────────────────────────────────────


class GuardrailTestCaseCreate(BaseModel):
    guardrail_rule_id: uuid.UUID
    name: str = Field(..., max_length=200)
    input_text: str
    input_metadata: dict[str, Any] = Field(default_factory=dict)
    expected_decision: GuardrailDecision


class GuardrailTestCaseResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    guardrail_rule_id: uuid.UUID
    name: str
    input_text: str
    input_metadata: dict[str, Any]
    expected_decision: str
    created_at: datetime

    model_config = {"from_attributes": True}


class GuardrailTestCaseList(BaseModel):
    items: list[GuardrailTestCaseResponse]
    total: int


class GuardrailRegressionResult(BaseModel):
    test_case_id: uuid.UUID
    test_case_name: str
    expected_decision: str
    actual_decision: str
    passed: bool
    latency_ms: float
    reason: str | None = None


class GuardrailRegressionReport(BaseModel):
    guardrail_rule_id: uuid.UUID
    guardrail_name: str
    total_cases: int
    passed: int
    failed: int
    results: list[GuardrailRegressionResult]


# ── Built-in Content Filter Config ───────────────────────────────────────────


class ContentFilterConfig(BaseModel):
    filter_name: str
    severity: GuardrailSeverity = "medium"
    enabled: bool = True


class ContentFilterActivation(BaseModel):
    filters: list[ContentFilterConfig]


class ContentFilterStatus(BaseModel):
    filter_name: str
    description: str
    severity: str
    enabled: bool
    category: str


class ContentFilterListResponse(BaseModel):
    filters: list[ContentFilterStatus]


# ── Batch Test ───────────────────────────────────────────────────────────────


class BatchTestResult(BaseModel):
    row_index: int
    input_text: str
    decisions: list[GuardrailTestResult]
    overall_decision: str


class BatchTestResponse(BaseModel):
    total_rows: int
    total_blocks: int
    total_allows: int
    total_modifications: int
    results: list[BatchTestResult]


# ── Templates ────────────────────────────────────────────────────────────────


class GuardrailTemplate(BaseModel):
    template_id: str
    name: str
    description: str
    mode: str
    default_logic: str
    default_config: dict[str, Any]
    category: str


# ── Feedback ────────────────────────────────────────────────────────────────


class GuardrailFeedbackInput(BaseModel):
    is_false_positive: bool = True
    reason: str | None = Field(None, max_length=500)


# ── Guardrail Alerts ────────────────────────────────────────────────────────

GuardrailAlertType = Literal[
    "block_rate_spike", "error_rate", "latency_degradation", "new_content_pattern"
]
GuardrailAlertSeverity = Literal["info", "warning", "critical"]
GuardrailAlertStatus = Literal["active", "acknowledged", "resolved"]


class GuardrailAlertResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    alert_type: str
    severity: str
    title: str
    description: str | None
    metric_value: float | None
    threshold_value: float | None
    guardrail_rule_id: uuid.UUID | None
    guardrail_name: str | None
    alert_metadata: dict[str, Any]
    status: str
    acknowledged_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class GuardrailAlertList(BaseModel):
    items: list[GuardrailAlertResponse]
    total: int


class GuardrailAlertCreate(BaseModel):
    alert_type: GuardrailAlertType
    severity: GuardrailAlertSeverity = "warning"
    title: str = Field(..., max_length=200)
    description: str | None = Field(None, max_length=2000)
    metric_value: float | None = None
    threshold_value: float | None = None
    guardrail_rule_id: uuid.UUID | None = None
    guardrail_name: str | None = None
    alert_metadata: dict[str, Any] = Field(default_factory=dict)
