"""Contract: gateway-rs payloads match the API's runtime schemas (Wave 3.5 item 28).

The fixtures in ``apps/gateway-rs/contract/`` are written by gateway-rs's own tests from
its real structs and event builders (``cargo test contract``; ``UPDATE_CONTRACT=1`` to
regenerate). Here each one is validated against the Pydantic model the API parses it
with, and its keys must all be fields of that model, because the API ignores unknown
fields: a field renamed on one side only would otherwise be dropped silently.

The other direction: ``preflight_response.json`` is written here from the API's
``GatewayRuntimePreflightResponse`` with every field set, and gateway-rs's test must
deserialize it. Regenerate with ``UPDATE_CONTRACT=1 uv run pytest
tests/test_contract_gateway_rs.py``, then run ``cargo test contract``.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

import pytest
from pydantic import BaseModel
from runledger_api.schemas.gateway import (
    GatewayRuntimeEvent,
    GatewayRuntimeEventBatchRequest,
    GatewayRuntimeExecutionStep,
    GatewayRuntimeFinalizeRequest,
    GatewayRuntimeMirrorRequest,
    GatewayRuntimePreflightRequest,
    GatewayRuntimePreflightResponse,
    GatewayRuntimeProviderExecuteRequest,
    GatewayRuntimeRouteResultRequest,
)

GATEWAY_RS = Path(__file__).resolve().parents[2] / "gateway-rs"
CONTRACT = GATEWAY_RS / "contract"
MAIN_RS = GATEWAY_RS / "src" / "main.rs"

WS = uuid.UUID("00000000-0000-4000-8000-000000000001")
ROUTE = uuid.UUID("00000000-0000-4000-8000-000000000002")
KEY = uuid.UUID("00000000-0000-4000-8000-000000000003")
REQ = uuid.UUID("00000000-0000-4000-8000-000000000004")

# fixture → (API model, Rust struct that produces it)
RS_TO_API: dict[str, tuple[type[BaseModel], str]] = {
    "preflight_request.json": (GatewayRuntimePreflightRequest, "RuntimePreflightRequest"),
    "finalize_request.json": (GatewayRuntimeFinalizeRequest, "RuntimeFinalizeRequest"),
    "provider_execute_request.json": (
        GatewayRuntimeProviderExecuteRequest,
        "RuntimeProviderExecuteRequest",
    ),
    "route_result_request.json": (GatewayRuntimeRouteResultRequest, "RuntimeRouteResultRequest"),
    "mirror_request.json": (GatewayRuntimeMirrorRequest, "RuntimeMirrorRequest"),
    "runtime_event_batch.json": (GatewayRuntimeEventBatchRequest, "RuntimeEventBatch"),
}


def _load(name: str) -> dict:
    return json.loads((CONTRACT / name).read_text(encoding="utf-8"))


def _rust_struct_fields(name: str) -> set[str]:
    src = MAIN_RS.read_text(encoding="utf-8")
    m = re.search(rf"struct {name} \{{(.*?)\n\}}", src, re.S)
    assert m, f"struct {name} not found in main.rs"
    fields, skipped = set(), False
    for line in m.group(1).splitlines():
        line = line.strip()
        if line.startswith("#[serde(") and re.search(r"\bskip\b(?!_)", line):
            skipped = True  # never on the wire (e.g. decision_record on the preflight)
            continue
        field = re.match(r"(\w+):", line)
        if field:
            if not skipped:
                fields.add(field.group(1))
            skipped = False
    return fields


@pytest.mark.parametrize("fixture", sorted(RS_TO_API))
def test_gateway_payload_validates_against_api_schema(fixture):
    model, rust_struct = RS_TO_API[fixture]
    data = _load(fixture)
    model.model_validate(data)
    unknown = set(data) - set(model.model_fields)
    assert not unknown, f"{fixture}: gateway-rs sends fields the API ignores: {unknown}"
    # The fixture covers the whole struct (so a new Rust field shows up here).
    assert set(data) == _rust_struct_fields(rust_struct), f"{fixture} is stale: regenerate it"
    required = {n for n, f in model.model_fields.items() if f.is_required()}
    assert required <= set(data), f"{fixture}: missing required API fields {required - set(data)}"


def test_runtime_events_match_the_event_schema():
    batch = _load("runtime_event_batch.json")
    kinds = {e["event_type"] for e in batch["events"]}
    assert kinds == {"gateway.request.completed", "gateway.request.rejected"}
    for event in batch["events"]:
        parsed = GatewayRuntimeEvent.model_validate(event)
        unknown = set(event) - set(GatewayRuntimeEvent.model_fields)
        assert not unknown, f"{event['event_type']}: fields the API ignores: {unknown}"
        assert parsed.workspace_id == WS
        assert parsed.request_id == REQ


def _example_preflight_response() -> dict:
    """Every field of the API's preflight response, set, as the API serializes it."""
    step = GatewayRuntimeExecutionStep(
        route_id=ROUTE,
        alias="gpt-4o-mini",
        provider="openai",
        target_model="gpt-4o-mini",
        execution_mode="direct_http",
        base_url="https://api.openai.com/v1",
        api_key_env_var="OPENAI_API_KEY",
        priority=1,
        timeout_ms=30000,
        retry_count=1,
        region="eu",
        deployment_status="healthy",
        trigger="primary",
        required_error_triggers=[],
        decision_reason="primary",
        request_method="POST",
        request_url="https://api.openai.com/v1/chat/completions",
        request_headers={"content-type": "application/json"},
        request_body={"model": "gpt-4o-mini", "messages": [], "stream": False},
        mirror_sample_pct=0.0,
    )
    resp = GatewayRuntimePreflightResponse(
        api_key_id=KEY,
        workspace_id=WS,
        tenant_id=uuid.UUID("00000000-0000-4000-8000-000000000005"),
        auth_mode="api_key",
        model_requested="gpt-4o-mini",
        route_alias="gpt-4o-mini",
        preferred_region="eu",
        request_tags=["a"],
        missing_metadata=[],
        cache_hit_kind=None,
        cached_response=None,
        cache_key="k",
        semantic_scope="scope",
        prepared_messages=[{"role": "user", "content": "hi"}],
        effective_tools=None,
        effective_reasoning_effort=None,
        compiler_enabled=False,
        compiler_config=None,
        semantic_cache_enabled=False,
        guardrails_enabled=True,
        ir_decision=None,
        decision_reason="primary",
        execution_steps=[step],
        request_id=REQ,
        decision={"route": {"alias": "gpt-4o-mini"}},
        decision_header="route=gpt-4o-mini",
        buffer_stream=True,
        buffer_stream_reason="post-call guardrails are active",
        spend_plan={
            "steps": {
                str(ROUTE): {
                    "input_per_1m": "0.15",
                    "output_per_1m": "0.60",
                    "budget_keys": [f"rl:budget:{WS}:pending:2026-12"],
                }
            }
        },
        post_call_checks=False,
        tool_call_rules=False,
    )
    return json.loads(resp.model_dump_json())


def test_preflight_response_fixture_is_the_api_serialization():
    example = _example_preflight_response()
    assert set(example) == set(GatewayRuntimePreflightResponse.model_fields), (
        "set every field in _example_preflight_response"
    )
    path = CONTRACT / "preflight_response.json"
    if os.getenv("UPDATE_CONTRACT"):
        path.write_text(json.dumps(example, indent=2) + "\n", encoding="utf-8")
    assert _load("preflight_response.json") == example, (
        "the API's preflight response changed: regenerate the fixture (UPDATE_CONTRACT=1) "
        "and run `cargo test contract` in apps/gateway-rs"
    )


def test_rust_reads_only_fields_the_api_sends():
    """Every field gateway-rs's RuntimePreflightResponse / RuntimeExecutionStep declares
    exists in the API's model (a Rust-only field would always be its default)."""
    for rust, model in [
        ("RuntimePreflightResponse", GatewayRuntimePreflightResponse),
        ("RuntimeExecutionStep", GatewayRuntimeExecutionStep),
    ]:
        rust_fields = _rust_struct_fields(rust)
        # Response formats are added by preflight only for some direct providers.
        extra = (
            rust_fields - set(model.model_fields) - {"response_format", "provider_stream_format"}
        )
        assert not extra, f"{rust} reads fields the API never sends: {extra}"
