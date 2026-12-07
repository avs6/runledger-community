"""W4-A: the Headroom runtime path in the API.

Route config validation, the X-RunLedger-Headroom override, the compiler client
keeping the token_report, the decision trace and header, the TPM reservation rebased
onto the compressed prompt, the recorded savings columns and the fail-open paths."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from runledger_api.main import app
from runledger_api.routers import gateway_runtime as rt
from runledger_api.schemas.gateway import (
    GatewayRequestDetail,
    GatewayRequestResponse,
    GatewayRouteCreate,
    GatewayRouteUpdate,
    GatewayRuntimePreflightRequest,
    HeadroomSettings,
)
from runledger_api.services import context_compiler
from runledger_api.services.budget_tier_enforcement import rebase_tier_estimate
from runledger_api.services.gateway import headroom_columns
from runledger_api.services.gateway_decision import DecisionTrace

ROUTE = {
    "alias": "a",
    "provider": "openai",
    "target_model": "gpt-4o-mini",
}

# ── Route config validation ──────────────────────────────────────────────────


def test_headroom_defaults_match_the_contract() -> None:
    assert HeadroomSettings().model_dump() == {
        "enabled": False,
        "mode": "cache",
        "kompress": True,
        "compressors": None,
        "protect_recent_turns": 2,
        "min_tokens": 500,
        "lossless_only": False,
        "verbosity_steering": False,
    }


def test_route_create_normalises_the_headroom_block() -> None:
    body = GatewayRouteCreate(
        **ROUTE,
        context_compiler_enabled=True,
        context_compiler_config={"token_threshold": 0, "headroom": {"enabled": True}},
    )
    cfg = body.context_compiler_config or {}
    assert cfg["token_threshold"] == 0
    assert cfg["headroom"]["enabled"] is True and cfg["headroom"]["mode"] == "cache"


@pytest.mark.parametrize(
    "bad",
    [
        {"mode": "turbo"},
        {"compressors": ["nope"]},
        {"protect_recent_turns": -1},
        {"min_tokens": -5},
        {"ccr": True},  # CCR is not offered: unknown keys are refused
    ],
)
def test_route_create_rejects_bad_headroom(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GatewayRouteCreate(**ROUTE, context_compiler_config={"headroom": bad})


def test_retired_keys_still_validate() -> None:
    # Stored configs written for the retired stages keep working (the compiler ignores them).
    body = GatewayRouteCreate(
        **ROUTE,
        context_compiler_config={
            "compression_rate": 0.5,
            "compress_when": "always",
            "stages": {"tool_output": True, "compress": True},
        },
    )
    assert (body.context_compiler_config or {})["compression_rate"] == 0.5


def test_merge_update_keeps_nulls_and_validates_the_rest() -> None:
    body = GatewayRouteUpdate(
        merge_configs=True,
        context_compiler_config={"headroom": {"mode": "agent", "compressors": None}},
    )
    assert (body.context_compiler_config or {})["headroom"] == {
        "mode": "agent",
        "compressors": None,
    }
    with pytest.raises(ValidationError):
        GatewayRouteUpdate(context_compiler_config={"headroom": {"mode": "x"}})
    with pytest.raises(ValidationError):
        GatewayRouteUpdate(context_compiler_config={"headroom": "on"})


# ── The per-request override ─────────────────────────────────────────────────


def test_override_header_values() -> None:
    assert rt._headroom_override(None) is None
    assert rt._headroom_override("  ") is None
    for value in ("off", "cache", "token", "agent"):
        assert rt._headroom_override(value) == value
    assert rt._headroom_override(" Token ") == "token"
    with pytest.raises(HTTPException) as exc:
        rt._headroom_override("max")
    assert exc.value.status_code == 400


def test_preflight_request_carries_the_header() -> None:
    req = GatewayRuntimePreflightRequest.model_validate(
        {"raw_key": "k", "body": {"model": "m", "messages": []}, "headroom_header": "agent"}
    )
    assert req.headroom_header == "agent"
    schema = app.openapi()["components"]["schemas"]["GatewayRuntimePreflightRequest"]
    assert "headroom_header" in schema["properties"]


def test_session_id_comes_from_metadata() -> None:
    assert rt._session_id_from({"session_id": "s1"}) == "s1"
    assert rt._session_id_from({"runledger.session_id": "s2", "session_id": "x"}) == "s2"
    assert rt._session_id_from({"session": 42}) == "42"
    assert rt._session_id_from({}) is None


def test_route_headroom_enabled() -> None:
    assert rt._route_headroom_enabled({"headroom": {"enabled": True}})
    assert not rt._route_headroom_enabled({"headroom": {"enabled": False}})
    assert not rt._route_headroom_enabled(None)


# ── Compiler client: token_report is kept, failures fail open ────────────────


def _mock_compiler(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []
    real = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        def wrapped(request: httpx.Request) -> httpx.Response:
            seen.append(json.loads(request.content))
            return handler(request)

        kwargs["transport"] = httpx.MockTransport(wrapped)
        return real(*args, **kwargs)

    monkeypatch.setattr(context_compiler, "_SVC_URL", "http://compiler.test")
    monkeypatch.setattr(context_compiler.httpx, "AsyncClient", factory)
    return seen


@pytest.mark.asyncio
async def test_compile_messages_returns_the_token_report(monkeypatch: pytest.MonkeyPatch) -> None:
    report = {
        "before": 100,
        "after": 40,
        "saved": 60,
        "per_stage": {"headroom": 60},
        "headroom": {"status": "applied", "mode": "cache", "tokens_saved": 60},
    }
    seen = _mock_compiler(
        monkeypatch,
        lambda r: httpx.Response(
            200,
            json={
                "messages": [{"role": "user", "content": "short"}],
                "tools": None,
                "token_report": report,
                "dropped": [],
                "deprecations": ["stages.tool_output is retired"],
            },
        ),
    )
    msgs, tools, got = await context_compiler.compile_messages(
        [{"role": "user", "content": "long"}],
        {"headroom": {"enabled": True}},
        workspace="w",
        session_id="s1",
        model="gpt-4o",
        headroom_override="token",
    )
    assert msgs == [{"role": "user", "content": "short"}] and tools is None
    assert got is not None and got["headroom"]["tokens_saved"] == 60
    assert got["deprecations"] == ["stages.tool_output is retired"]
    assert seen[0]["session_id"] == "s1"
    assert seen[0]["model"] == "gpt-4o"
    assert seen[0]["headroom_override"] == "token"


@pytest.mark.asyncio
async def test_compile_messages_fails_open(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_compiler(monkeypatch, lambda r: httpx.Response(503))
    original = [{"role": "user", "content": "long"}]
    msgs, tools, report = await context_compiler.compile_messages(original, None, workspace="w")
    assert msgs is original and tools is None and report is None


@pytest.mark.asyncio
async def test_compile_messages_without_a_compiler_is_a_no_op(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(context_compiler, "_SVC_URL", "")
    original = [{"role": "user", "content": "x"}]
    assert await context_compiler.compile_messages(original, None) == (original, None, None)


# ── Decision trace and header ────────────────────────────────────────────────


def test_headroom_decision_from_the_report() -> None:
    hr = rt._headroom_decision(
        {
            "headroom": {
                "status": "applied",
                "mode": "cache",
                "tokens_before": 1000,
                "tokens_after": 600,
                "tokens_saved": 400,
                "reason": None,
                "transforms": ["router:smart_crusher:0.4"],
            }
        },
        requested=True,
    )
    assert hr == {
        "status": "applied",
        "mode": "cache",
        "tokens_before": 1000,
        "tokens_after": 600,
        "tokens_saved": 400,
        "cost_saved_usd": None,
        "reason": None,
    }


def test_headroom_decision_fails_open_when_the_compiler_gives_no_report() -> None:
    hr = rt._headroom_decision(None, requested=True)
    assert hr is not None
    assert hr["status"] == "failed_open" and hr["reason"] == "compiler_unavailable"
    assert rt._headroom_decision(None, requested=False) is None
    # Compiler ran for other stages, Headroom not configured: nothing in the trace.
    assert rt._headroom_decision({"headroom": {"status": "skipped"}}, requested=False) is None


def test_decision_carries_headroom_and_the_header_summarises_it() -> None:
    trace = DecisionTrace(request_id=uuid.uuid4(), model_requested="m")
    assert "headroom" not in trace.as_dict() and "headroom" not in trace.header()
    trace.headroom = {
        "status": "applied",
        "mode": "token",
        "tokens_before": 900,
        "tokens_after": 500,
        "tokens_saved": 400,
        "cost_saved_usd": "0.00006",
        "reason": None,
    }
    data = trace.as_dict()
    assert data["headroom"]["tokens_saved"] == 400
    assert {"status", "mode", "tokens_saved", "cost_saved_usd", "reason"} <= set(data["headroom"])
    header = trace.header()
    assert "headroom=applied/token" in header
    assert "headroom_saved=400" in header
    assert "headroom_saved_usd=0.00006" in header

    trace.headroom = {"status": "failed_open", "mode": None, "reason": "compiler_unavailable"}
    assert "headroom=failed_open" in trace.header()
    assert "headroom_saved" not in trace.header()


# ── Budgets estimate on the compressed request ───────────────────────────────


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.evals: list[tuple[Any, ...]] = []

    async def get(self, key: str) -> str | None:
        return self.kv.get(key)

    async def set(self, key: str, value: str, px: int | None = None) -> None:
        self.kv[key] = value

    async def eval(self, *args: Any) -> int:
        self.evals.append(args)
        return 1


@pytest.mark.asyncio
async def test_tpm_reservation_is_rebased_onto_the_compressed_prompt() -> None:
    import time

    redis = _FakeRedis()
    request_id = uuid.uuid4()
    ts = int(time.time() * 1000)
    redis.kv[f"rl:tier:tpm_res:{request_id}"] = json.dumps(
        {"key": "rl:tier:tpm:k", "ts": ts, "est": 5000}
    )
    delta = await rebase_tier_estimate(redis, request_id, 1200)
    assert delta == -3800
    # The correction lands at the reservation's own timestamp, in the key's window...
    assert redis.evals[0][2] == "rl:tier:tpm:k" and redis.evals[0][3] == ts
    assert str(redis.evals[0][4]).startswith(f"{ts}:-3800:")
    # ...and finalize will settle against the new estimate.
    assert json.loads(redis.kv[f"rl:tier:tpm_res:{request_id}"])["est"] == 1200


@pytest.mark.asyncio
async def test_tpm_rebase_without_a_reservation_is_a_no_op() -> None:
    redis = _FakeRedis()
    assert await rebase_tier_estimate(redis, uuid.uuid4(), 10) is None
    assert await rebase_tier_estimate(redis, None, 10) is None
    assert redis.evals == []


# ── Recorded savings ─────────────────────────────────────────────────────────


def test_headroom_columns() -> None:
    cols = headroom_columns(
        {
            "status": "applied",
            "mode": "cache",
            "tokens_before": 1000,
            "tokens_after": 600,
            "tokens_saved": 400,
            "cost_saved_usd": "0.0001",
            "reason": "cache_fallback:no_session_id",
        }
    )
    assert cols == {
        "headroom_status": "applied",
        "headroom_reason": "cache_fallback:no_session_id",
        "headroom_mode": "cache",
        "headroom_tokens_before": 1000,
        "headroom_tokens_after": 600,
        "headroom_tokens_saved": 400,
        "headroom_cost_saved_usd": Decimal("0.0001"),
    }
    assert headroom_columns(None) == {}
    assert headroom_columns({"status": "weird"}) == {}


@pytest.mark.asyncio
async def test_cost_saved_is_priced_at_the_route() -> None:
    route = SimpleNamespace(id=uuid.uuid4(), provider="openai", target_model="gpt-4o-mini")
    with patch.object(rt, "calculate_cost", AsyncMock(return_value=Decimal("0.00006"))) as calc:
        assert await rt._headroom_cost_saved(AsyncMock(), route, uuid.uuid4(), 400) == "0.00006"
    assert calc.await_args.kwargs["input_tokens"] == 400
    assert calc.await_args.kwargs["output_tokens"] == 0
    assert await rt._headroom_cost_saved(AsyncMock(), route, uuid.uuid4(), 0) is None
    with patch.object(rt, "calculate_cost", AsyncMock(side_effect=RuntimeError("x"))):
        assert await rt._headroom_cost_saved(AsyncMock(), route, uuid.uuid4(), 5) is None


def test_request_list_and_detail_expose_the_savings() -> None:
    fields = {
        "headroom_status",
        "headroom_reason",
        "headroom_mode",
        "headroom_tokens_before",
        "headroom_tokens_after",
        "headroom_tokens_saved",
        "headroom_cost_saved_usd",
    }
    assert fields <= set(GatewayRequestResponse.model_fields)
    assert fields <= set(GatewayRequestDetail.model_fields)
    paths = app.openapi()["paths"]
    assert "get" in paths["/gateway/requests/{request_id}"]


def test_the_compression_service_is_not_called_anywhere() -> None:
    import pathlib

    root = pathlib.Path(rt.__file__).resolve().parents[1]
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "COMPRESSION_SVC_URL" not in text, path
        assert "runledger-compression" not in text, path
