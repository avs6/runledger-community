"""Shared gateway router imports, type aliases, and helpers."""

from __future__ import annotations

import logging
import math  # noqa: F401
import os
import random  # noqa: F401
import time  # noqa: F401
import uuid  # noqa: F401
from collections.abc import AsyncGenerator  # noqa: F401
from datetime import UTC, datetime, timedelta  # noqa: F401
from decimal import Decimal  # noqa: F401
from typing import Annotated, Any
from urllib.parse import urlencode

import httpx  # noqa: F401
import sqlalchemy as sa  # noqa: F401
from fastapi import Depends, Header, HTTPException, Query, Request, status  # noqa: F401
from fastapi.responses import Response, StreamingResponse  # noqa: F401
from sqlalchemy import func, select  # noqa: F401
from sqlalchemy.ext.asyncio import AsyncSession

import runledger_api.services.context_compiler as context_compiler  # noqa: F401
import runledger_api.services.intelligent_router as intelligent_router  # noqa: F401
import runledger_api.services.semantic_cache as semantic_cache_svc  # noqa: F401
from runledger_api.core.db import get_db
from runledger_api.core.deps import (
    get_current_api_key,
    get_current_workspace,
    require_admin,
    require_org_admin,
)
from runledger_api.models.events import (  # noqa: F401
    AgentRun,
    ProviderCall,
    RunStatusEnum,
    Span,
    SpanStatusEnum,
    SpanTypeEnum,
)
from runledger_api.models.gateway import (
    GatewayPassThroughEndpoint,
    GatewayRequest,  # noqa: F401
    GatewayRoute,
    GatewayRoutingGroup,
    RoutingPolicy,  # noqa: F401
)
from runledger_api.models.tenant import ApiKey, TenantUser, User, Workspace
from runledger_api.schemas.gateway import (  # noqa: F401
    GatewayBenchmarkComparisonItem,
    GatewayBenchmarkComparisonList,
    GatewayCompletionRequest,
    GatewayDeploymentHealthItem,
    GatewayDeploymentHealthList,
    GatewayPassThroughEndpointCreate,
    GatewayPassThroughEndpointList,
    GatewayPassThroughEndpointResponse,
    GatewayPassThroughEndpointStats,
    GatewayPassThroughEndpointStatsList,
    GatewayPassThroughEndpointUpdate,
    GatewayPassThroughTestRequest,
    GatewayPassThroughTestResponse,
    GatewayRateLimitOverview,
    GatewayRateLimitTier,
    GatewayRequestList,
    GatewayRequestResponse,
    GatewayRouteCreate,
    GatewayRouteList,
    GatewayRouteResponse,
    GatewayRouteStats,
    GatewayRouteUpdate,
    GatewayRoutingGroupCreate,
    GatewayRoutingGroupList,
    GatewayRoutingGroupResponse,
    GatewayRoutingGroupRouteSummary,
    GatewayRoutingGroupUpdate,
    GatewayRoutingStrategyComparison,
    GatewayRoutingStrategyComparisonItem,
    GatewayRuntimeApiKeyResolveRequest,
    GatewayRuntimeApiKeyResolveResponse,
    GatewayRuntimeEventBatchRequest,
    GatewayRuntimeEventBatchResponse,
    GatewayRuntimeFinalizeRequest,
    GatewayRuntimeFinalizeResponse,
    GatewayRuntimeMirrorRequest,
    GatewayRuntimePreflightRequest,
    GatewayRuntimePreflightResponse,
    GatewayRuntimeProviderExecuteRequest,
    GatewayRuntimeRouteResultRequest,
    GatewayRuntimeSnapshotResponse,
    GatewayStats,
    RoutingPolicyActionResponse,
    RoutingPolicyAnalysisResponse,
    RoutingPolicyCreate,
    RoutingPolicyList,
    RoutingPolicyPromotionRequest,
    RoutingPolicyResponse,
    RoutingPolicyUpdate,
    RoutingPolicyVariantMetrics,
    RoutingRecommendationModel,
    RoutingRecommendationResponse,
)
from runledger_api.services.auth import verify_api_key
from runledger_api.services.gateway import (  # noqa: F401
    _apply_prompt_overrides,
    _override_value,
    _response_text,
    _shadow_similarity,
    check_cache,
    choose_route_for_alias,
    forward_request,
    increment_hit_count,
    make_cache_key,
    record_gateway_request,
    resolve_request_tags,
    select_routes,
    store_cache,
    stream_request,
)
from runledger_api.services.gateway_controls import (  # noqa: F401
    check_cost_cap,
    check_per_user_rpm,
)
from runledger_api.services.gateway_providers import VertexAdapter, _is_reasoning_model
from runledger_api.services.gateway_redact import redact_messages  # noqa: F401
from runledger_api.services.gateway_runtime import (  # noqa: F401
    build_gateway_runtime_snapshot,
    ingest_gateway_runtime_events,
    verify_gateway_runtime_signature,
)
from runledger_api.services.guardrails import evaluate_guardrails  # noqa: F401
from runledger_api.services.pricing import calculate_cost  # noqa: F401
from runledger_api.services.provider_credentials import (
    RouteConfigRejected,
    check_base_url,
    env_var_allowed,
    openai_compatible_target,
    resolve_key,
)
from runledger_api.services.routing import analyze_routing_policy  # noqa: F401
from runledger_api.services.security import (
    authenticate_oidc_token,
    enforce_required_metadata,  # noqa: F401
    evaluate_ip_acl,  # noqa: F401
    get_client_ip,  # noqa: F401
)

__all__ = [
    # stdlib re-exports
    "math",
    "random",
    "time",
    "uuid",
    "AsyncGenerator",
    "UTC",
    "datetime",
    "timedelta",
    "Decimal",
    "Any",
    "Annotated",
    # third-party re-exports
    "httpx",
    "sa",
    "Depends",
    "Header",
    "HTTPException",
    "Query",
    "Request",
    "status",
    "Response",
    "StreamingResponse",
    "func",
    "select",
    "AsyncSession",
    # module re-exports
    "context_compiler",
    "intelligent_router",
    "semantic_cache_svc",
    # db / deps
    "get_db",
    "get_current_api_key",
    "get_current_workspace",
    "require_admin",
    "require_org_admin",
    # models
    "GatewayPassThroughEndpoint",
    "GatewayRequest",
    "GatewayRoute",
    "GatewayRoutingGroup",
    "RoutingPolicy",
    "AgentRun",
    "ProviderCall",
    "RunStatusEnum",
    "Span",
    "SpanStatusEnum",
    "SpanTypeEnum",
    "ApiKey",
    "TenantUser",
    "User",
    "Workspace",
    # schemas
    "GatewayBenchmarkComparisonItem",
    "GatewayBenchmarkComparisonList",
    "GatewayCompletionRequest",
    "GatewayDeploymentHealthItem",
    "GatewayDeploymentHealthList",
    "GatewayPassThroughEndpointCreate",
    "GatewayPassThroughEndpointList",
    "GatewayPassThroughEndpointResponse",
    "GatewayPassThroughEndpointStats",
    "GatewayPassThroughEndpointStatsList",
    "GatewayPassThroughEndpointUpdate",
    "GatewayPassThroughTestRequest",
    "GatewayPassThroughTestResponse",
    "GatewayRateLimitOverview",
    "GatewayRateLimitTier",
    "GatewayRequestList",
    "GatewayRequestResponse",
    "GatewayRouteCreate",
    "GatewayRouteList",
    "GatewayRouteResponse",
    "GatewayRouteStats",
    "GatewayRouteUpdate",
    "GatewayRoutingGroupCreate",
    "GatewayRoutingGroupList",
    "GatewayRoutingGroupResponse",
    "GatewayRoutingGroupRouteSummary",
    "GatewayRoutingGroupUpdate",
    "GatewayRoutingStrategyComparison",
    "GatewayRoutingStrategyComparisonItem",
    "GatewayRuntimeApiKeyResolveRequest",
    "GatewayRuntimeApiKeyResolveResponse",
    "GatewayRuntimeEventBatchRequest",
    "GatewayRuntimeEventBatchResponse",
    "GatewayRuntimeFinalizeRequest",
    "GatewayRuntimeFinalizeResponse",
    "GatewayRuntimeMirrorRequest",
    "GatewayRuntimePreflightRequest",
    "GatewayRuntimePreflightResponse",
    "GatewayRuntimeProviderExecuteRequest",
    "GatewayRuntimeRouteResultRequest",
    "GatewayRuntimeSnapshotResponse",
    "GatewayStats",
    "RoutingPolicyActionResponse",
    "RoutingPolicyAnalysisResponse",
    "RoutingPolicyCreate",
    "RoutingPolicyList",
    "RoutingPolicyPromotionRequest",
    "RoutingPolicyResponse",
    "RoutingPolicyUpdate",
    "RoutingPolicyVariantMetrics",
    "RoutingRecommendationModel",
    "RoutingRecommendationResponse",
    # services
    "verify_api_key",
    "_apply_prompt_overrides",
    "_override_value",
    "_response_text",
    "_shadow_similarity",
    "check_cache",
    "choose_route_for_alias",
    "forward_request",
    "increment_hit_count",
    "make_cache_key",
    "record_gateway_request",
    "resolve_request_tags",
    "select_routes",
    "store_cache",
    "stream_request",
    "check_cost_cap",
    "check_per_user_rpm",
    "VertexAdapter",
    "redact_messages",
    "build_gateway_runtime_snapshot",
    "ingest_gateway_runtime_events",
    "verify_gateway_runtime_signature",
    "evaluate_guardrails",
    "calculate_cost",
    "analyze_routing_policy",
    "authenticate_oidc_token",
    "enforce_required_metadata",
    "evaluate_ip_acl",
    "get_client_ip",
    # type aliases
    "DbDep",
    "WorkspaceDep",
    "OrgAdminDep",
    "AdminDep",
    "ApiKeyDep",
    # helpers
    "log",
    "urlencode",
    "os",
    "_config_fingerprint",
    "_segment_key",
    "_serialize_gateway_route",
    "_serialize_routing_group",
    "_runtime_request_body",
    "_runtime_direct_provider_request",
    "_PASSTHROUGH_ALLOWED_REQUEST_HEADERS",
    "_PASSTHROUGH_ALLOWED_RESPONSE_HEADERS",
    "_resolve_gateway_workspace",
    "_resolve_gateway_bearer_token",
    "_build_passthrough_headers",
    "_build_passthrough_target_url",
]

log = logging.getLogger(__name__)

DbDep = Annotated[AsyncSession, Depends(get_db)]
WorkspaceDep = Annotated[Workspace, Depends(get_current_workspace)]
OrgAdminDep = Annotated[tuple[Workspace, User, TenantUser | None], Depends(require_org_admin)]
AdminDep = Annotated[None, Depends(require_admin)]
ApiKeyDep = Annotated[ApiKey, Depends(get_current_api_key)]


def _config_fingerprint(
    *,
    model_used: str | None,
    semantic_cache: bool,
    compiler_enabled: bool,
    compiler_config: dict[str, Any] | None,
    ir_decision: dict[str, Any] | None,
) -> dict[str, Any]:
    """
    The optimization config a request ran under, captured so the flywheel can group
    traffic by (segment, config) and learn the cheapest config that holds the SLA.
    Only the *tunable* dimensions are recorded — the analyzer treats this as the key.
    """
    fp: dict[str, Any] = {
        "model": model_used,
        "semantic_cache": bool(semantic_cache),
        "context_compiler": bool(compiler_enabled),
        "routing": bool(ir_decision and ir_decision.get("alias")),
    }
    if compiler_enabled and isinstance(compiler_config, dict):
        stages = compiler_config.get("stages") or {}
        if isinstance(stages, dict):
            fp["stages"] = sorted(k for k, v in stages.items() if v)
        rate = compiler_config.get("compression_rate")
        if rate is not None and (stages.get("compress") if isinstance(stages, dict) else False):
            fp["compression_rate"] = rate
    if ir_decision and ir_decision.get("tier"):
        fp["tier"] = ir_decision.get("tier")
    return fp


def _segment_key(model_alias: str, ir_decision: dict[str, Any] | None) -> str:
    """Coarse label stamped at request time; the router's complexity×risk class when
    intelligent routing ran, otherwise the requested alias."""
    if ir_decision and ir_decision.get("complexity") and ir_decision.get("risk"):
        return f"{ir_decision['complexity']}x{ir_decision['risk']}"
    return model_alias


def _serialize_gateway_route(
    route: GatewayRoute,
    *,
    routing_group_name: str | None = None,
) -> GatewayRouteResponse:
    payload = GatewayRouteResponse.model_validate(route).model_dump()
    payload["routing_group_name"] = routing_group_name
    return GatewayRouteResponse(**payload)


def _serialize_routing_group(
    group: GatewayRoutingGroup,
    routes: list[GatewayRoute],
) -> GatewayRoutingGroupResponse:
    payload = GatewayRoutingGroupResponse.model_validate(group).model_dump()
    payload["route_count"] = len(routes)
    payload["routes"] = [
        GatewayRoutingGroupRouteSummary.model_validate(route).model_dump() for route in routes
    ]
    return GatewayRoutingGroupResponse(**payload)


def _runtime_request_body(
    *,
    body: GatewayCompletionRequest,
    route: GatewayRoute,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    reasoning_effort: str | None,
) -> dict[str, Any]:
    payload = body.model_dump(mode="json")
    payload["model"] = route.target_model
    payload["messages"] = messages
    payload["tools"] = tools
    # Same gate as the Python adapters (gateway_providers._is_reasoning_model): only
    # reasoning models accept reasoning_effort; others (e.g. most Ollama models) reject
    # the request with a 400, which broke intelligent routing's reasoning tiers.
    payload["reasoning_effort"] = (
        reasoning_effort if reasoning_effort and _is_reasoning_model(route.target_model) else None
    )
    return payload


class _DirectProviderResult:
    __slots__ = ("url", "headers", "response_format", "provider_stream_format")

    def __init__(
        self,
        url: str,
        headers: dict[str, str],
        response_format: str | None = None,
        provider_stream_format: str | None = None,
    ) -> None:
        self.url = url
        self.headers = headers
        self.response_format = response_format
        self.provider_stream_format = provider_stream_format

    def __getitem__(self, idx: int) -> Any:
        if idx == 0:
            return self.url
        if idx == 1:
            return self.headers
        raise IndexError(idx)

    def __bool__(self) -> bool:
        return True


def _check_route_host(route: GatewayRoute) -> None:
    """SSRF guard at request time: a route's base_url must still resolve to an allowed
    host (a DNS name may have been repointed at an internal address since it was saved)."""
    try:
        check_base_url(route.base_url, route.provider)
    except RouteConfigRejected as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Route {route.alias!r} points at a host that is not allowed: {exc}",
        ) from exc


def _runtime_direct_provider_request(
    *,
    route: GatewayRoute,
    request_body: dict[str, Any],
    stream: bool,
) -> _DirectProviderResult | None:
    provider = (route.provider or "").lower()
    _check_route_host(route)
    if provider in {"openai", "anthropic", "ollama", "vllm", "local", "groq", "mistral", "custom"}:
        if provider == "custom" and not route.base_url:
            return None
        base_url, api_key = openai_compatible_target(
            provider, route.base_url, route.api_key_env_var
        )
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return _DirectProviderResult(f"{base_url}/chat/completions", headers)
    if provider == "azure":
        cfg = route.config or {}
        api_key = resolve_key(route.api_key_env_var, "AZURE_OPENAI_API_KEY", provider)
        resource_endpoint = (route.base_url or "").rstrip("/")
        if not resource_endpoint:
            return None
        deployment = cfg.get("deployment_name") or route.target_model
        api_version = cfg.get("api_version") or "2024-02-01"
        return _DirectProviderResult(
            f"{resource_endpoint}/openai/deployments/{deployment}/chat/completions?api-version={api_version}",
            {
                "api-key": api_key,
                "Content-Type": "application/json",
            },
        )
    if provider == "vertex":
        try:
            adapter = VertexAdapter()
            contents, system_text = adapter._messages_to_gemini(request_body["messages"])  # type: ignore[attr-defined]
        except Exception:
            from runledger_api.services.gateway_providers import (
                _messages_to_gemini,  # noqa: PLC0415
            )

            contents, system_text = _messages_to_gemini(request_body["messages"])
        try:
            adapter = VertexAdapter()
            url, token = adapter._resolve(route)  # type: ignore[attr-defined]
            payload = adapter._build_gemini_payload(  # type: ignore[attr-defined]
                contents,
                system_text,
                max_tokens=request_body.get("max_tokens"),
                temperature=request_body.get("temperature"),
                top_p=request_body.get("top_p"),
                stop=request_body.get("stop"),
            )
            request_body.clear()
            request_body.update(payload)
            if stream:
                stream_url = url.replace(":generateContent", ":streamGenerateContent") + "?alt=sse"
                return _DirectProviderResult(
                    stream_url,
                    {
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                    },
                    response_format="gemini",
                    provider_stream_format="gemini_sse",
                )
            return _DirectProviderResult(
                url,
                {
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                response_format="gemini",
            )
        except Exception:
            return None
    if provider == "bedrock":
        return _bedrock_direct_provider_request(
            route=route, request_body=request_body, stream=stream
        )
    return None


def _bedrock_direct_provider_request(
    *,
    route: GatewayRoute,
    request_body: dict[str, Any],
    stream: bool,
) -> _DirectProviderResult | None:
    try:
        from runledger_api.services.gateway_providers import _messages_to_bedrock  # noqa: PLC0415

        cfg = route.config or {}
        region = (
            cfg.get("region")
            or os.getenv("BEDROCK_AWS_REGION")
            or os.getenv("AWS_DEFAULT_REGION", "us-east-1")
        )
        prefix = (route.api_key_env_var or "").rstrip("_") or "BEDROCK"
        if not env_var_allowed(prefix, "bedrock"):
            prefix = "BEDROCK"
        access_key = os.getenv(f"{prefix}_AWS_ACCESS_KEY_ID") or os.getenv("AWS_ACCESS_KEY_ID", "")
        secret_key = os.getenv(f"{prefix}_AWS_SECRET_ACCESS_KEY") or os.getenv(
            "AWS_SECRET_ACCESS_KEY", ""
        )
        if not access_key or not secret_key:
            return None

        converse_messages, system_msgs = _messages_to_bedrock(request_body.get("messages") or [])
        inference_config: dict[str, Any] = {}
        if request_body.get("max_tokens") is not None:
            inference_config["maxTokens"] = request_body["max_tokens"]
        if request_body.get("temperature") is not None:
            inference_config["temperature"] = request_body["temperature"]
        if request_body.get("top_p") is not None:
            inference_config["topP"] = request_body["top_p"]

        bedrock_payload: dict[str, Any] = {
            "modelId": route.target_model,
            "messages": converse_messages,
            "inferenceConfig": {k: v for k, v in inference_config.items() if v is not None},
        }
        if system_msgs:
            bedrock_payload["system"] = system_msgs

        model_id = route.target_model
        action = "converse-stream" if stream else "converse"
        url = f"https://bedrock-runtime.{region}.amazonaws.com/model/{model_id}/{action}"

        import json as _json  # noqa: PLC0415

        body_bytes = _json.dumps(bedrock_payload).encode()

        import botocore.auth  # noqa: PLC0415
        import botocore.awsrequest  # noqa: PLC0415
        import botocore.credentials  # noqa: PLC0415

        credentials = botocore.credentials.Credentials(access_key, secret_key)
        signer = botocore.auth.SigV4Auth(credentials, "bedrock", region)
        aws_request = botocore.awsrequest.AWSRequest(
            method="POST",
            url=url,
            data=body_bytes,
            headers={"Content-Type": "application/json"},
        )
        signer.add_auth(aws_request)

        signed_headers = {k: v for k, v in dict(aws_request.headers).items() if v is not None}

        request_body.clear()
        request_body.update(bedrock_payload)

        return _DirectProviderResult(
            url,
            signed_headers,
            response_format="bedrock_converse",
            provider_stream_format="bedrock_eventstream" if stream else None,
        )
    except Exception:
        return None


# ── Chat completions ────────────────────────────────────────────────────────────


ApiKeyDep = Annotated[ApiKey, Depends(get_current_api_key)]

_PASSTHROUGH_ALLOWED_REQUEST_HEADERS = {
    "accept",
    "accept-encoding",
    "content-type",
    "if-match",
    "if-none-match",
    "user-agent",
    "x-correlation-id",
    "x-request-id",
}
_PASSTHROUGH_ALLOWED_RESPONSE_HEADERS = {
    "cache-control",
    "content-length",
    "content-type",
    "etag",
    "last-modified",
}


async def _resolve_gateway_workspace(
    request: Request,
    db: AsyncSession,
    needed_scope: frozenset[str] | None = None,
) -> tuple[Workspace, ApiKey | None]:
    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    raw_bearer = auth_header.split(" ", 1)[1].strip()
    api_key = await verify_api_key(raw_bearer, db)
    oidc_auth = None if api_key is not None else await authenticate_oidc_token(raw_bearer, db)
    if api_key is None and oidc_auth is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    workspace = await _authorize_gateway_credential(db, api_key, oidc_auth, needed_scope)
    return workspace, api_key


async def _resolve_gateway_bearer_token(
    raw_bearer: str,
    db: AsyncSession,
    needed_scope: frozenset[str] | None = None,
) -> tuple[Workspace, ApiKey | None, Any | None]:
    api_key = await verify_api_key(raw_bearer, db)
    oidc_auth = None if api_key is not None else await authenticate_oidc_token(raw_bearer, db)
    if api_key is None and oidc_auth is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    workspace = await _authorize_gateway_credential(db, api_key, oidc_auth, needed_scope)
    return workspace, api_key, oidc_auth


async def _authorize_gateway_credential(
    db: AsyncSession,
    api_key: ApiKey | None,
    oidc_auth: Any | None,
    needed_scope: frozenset[str] | None = None,
) -> Workspace:
    """Same rules as the control-plane API: workspace/org status, session validity,
    and — for workload keys — the scope this entry point needs."""
    from runledger_api.core.deps import (  # noqa: PLC0415
        authorize_api_key,
        require_key_scope,
        validate_workspace_status,
    )

    if needed_scope is not None:
        require_key_scope(api_key, needed_scope)
    if api_key is not None:
        workspace, _owner = await authorize_api_key(api_key, db)
        return workspace
    return await validate_workspace_status(oidc_auth.workspace, db)


def _build_passthrough_headers(
    endpoint: GatewayPassThroughEndpoint,
    request: Request | None = None,
    source_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if request is not None:
        for key, value in request.headers.items():
            lowered = key.lower()
            if lowered in _PASSTHROUGH_ALLOWED_REQUEST_HEADERS:
                headers[key] = value
    for key, value in (source_headers or {}).items():
        lowered = key.lower()
        if lowered in _PASSTHROUGH_ALLOWED_REQUEST_HEADERS:
            headers[key] = value

    for key, value in (endpoint.header_config or {}).items():
        if value is not None:
            headers[str(key)] = str(value)

    auth_type = (endpoint.auth_type or "").lower()
    auth_config = endpoint.auth_config or {}
    if auth_type == "bearer" and auth_config.get("token"):
        headers["Authorization"] = f"Bearer {auth_config['token']}"
    elif auth_type == "api_key" and auth_config.get("value"):
        header_name = str(auth_config.get("header_name") or "x-api-key")
        headers[header_name] = str(auth_config["value"])

    return headers


def _build_passthrough_target_url(
    endpoint: GatewayPassThroughEndpoint,
    *,
    upstream_path: str = "",
    query_params: dict[str, Any] | None = None,
) -> str:
    upstream_base = endpoint.upstream_base_url.rstrip("/")
    path_prefix = (endpoint.path_prefix or "/").strip("/")
    upstream_suffix = upstream_path.strip("/")
    path_parts = [part for part in (path_prefix, upstream_suffix) if part]
    target_url = upstream_base
    if path_parts:
        target_url = f"{upstream_base}/{'/'.join(path_parts)}"

    merged_query: dict[str, Any] = {}
    for key, value in (endpoint.default_query or {}).items():
        if value is not None:
            merged_query[str(key)] = str(value)
    for key, value in (query_params or {}).items():
        if value is not None:
            merged_query[str(key)] = str(value)
    if merged_query:
        target_url = f"{target_url}?{urlencode(merged_query, doseq=True)}"
    return target_url
