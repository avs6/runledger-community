"""Wave 3.5 stream W3.5-A: buffered streams (item 10) and webhook-only plugins (item 11)."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError
from runledger_api.main import app
from runledger_api.schemas.plugins import PluginCreate, PluginUpdate
from runledger_api.services import guardrails, plugin_runner, tool_holds
from runledger_api.services import tool_policy_engine as engine


def rule(tool: str, action: str, **kw: Any) -> engine.PolicyRule:
    base: dict[str, Any] = dict(
        id=uuid.uuid4(),
        name=f"{action}:{tool}",
        tool_name=tool,
        action=action,
        condition_type="all",
        condition_config={},
        scope_type="workspace",
        scope_id=None,
        priority=100,
    )
    base.update(kw)
    return engine.PolicyRule(**base)


def arg_rule(action: str, tool: str = "wire") -> engine.PolicyRule:
    return rule(
        tool,
        action,
        condition_type="argument_contains",
        condition_config={"key": "amount", "value": "1000"},
    )


# ── Item 10: which streams are buffered ──────────────────────────────────────


def test_call_time_block_finds_argument_only_blocks() -> None:
    ctx = engine.ToolCallContext(tool_name="wire")
    assert engine.call_time_block([arg_rule("block")], ctx) is not None
    # Approvals are held up front (W2-E), definite rules are decided in preflight.
    assert engine.call_time_block([arg_rule("require_approval")], ctx) is None
    assert engine.call_time_block([rule("wire", "block")], ctx) is None
    assert engine.call_time_block([arg_rule("block", tool="other")], ctx) is None


async def _buffer_reason(tools: list[dict[str, Any]], rules: list[Any]) -> str | None:
    with (
        patch.object(engine, "load_rules", new=AsyncMock(return_value=rules)),
        patch.object(engine, "caller_access_group_ids", new=AsyncMock(return_value=frozenset())),
        patch.object(engine, "search_tool_ids_for", new=AsyncMock(return_value=frozenset())),
    ):
        return await tool_holds.stream_buffer_reason(
            AsyncMock(),
            uuid.uuid4(),
            tools,
            api_key_id=None,
            principal_user_id=None,
            end_user_id=None,
            feature_tag=None,
        )


@pytest.mark.asyncio
async def test_stream_buffer_reason_names_the_policy_and_tool() -> None:
    wire = [{"type": "function", "function": {"name": "wire"}}]
    reason = await _buffer_reason(wire, [arg_rule("block")])
    assert reason and "wire" in reason and "block:wire" in reason
    assert await _buffer_reason(wire, []) is None
    assert (
        await _buffer_reason([{"type": "function", "function": {"name": "s"}}], [arg_rule("block")])
        is None
    )
    assert await _buffer_reason(None, [arg_rule("block")]) is None


@pytest.mark.asyncio
async def test_has_response_guardrails_checks_response_modes() -> None:
    db = AsyncMock()
    result = MagicMock()
    result.first.return_value = (uuid.uuid4(),)
    db.execute = AsyncMock(return_value=result)
    assert await guardrails.has_response_guardrails(db, uuid.uuid4()) is True
    sql = str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True}))
    for mode in ("post_call", "during_call", "both"):
        assert mode in sql
    assert "pre_call" not in sql
    result.first.return_value = None
    assert await guardrails.has_response_guardrails(db, uuid.uuid4()) is False


def test_tool_call_arguments_are_parsed_for_key_rules() -> None:
    """Finalize sees OpenAI's JSON-string arguments; a keyed argument rule must match."""
    args = tool_holds.call_arguments('{"amount": "1000", "to": "x"}')
    assert args == {"amount": "1000", "to": "x"}
    ctx = engine.ToolCallContext(tool_name="wire", arguments=args)
    assert engine.evaluate([arg_rule("block")], ctx).action == "block"
    assert tool_holds.call_arguments("not json") == {"raw": "not json"}
    assert tool_holds.call_arguments("[1]") == {"raw": "[1]"}
    assert tool_holds.call_arguments({"a": 1}) == {"a": 1}
    assert tool_holds.call_arguments(None) is None


def test_preflight_response_carries_buffer_fields() -> None:
    schema = app.openapi()["components"]["schemas"]["GatewayRuntimePreflightResponse"]
    assert {"buffer_stream", "buffer_stream_reason"} <= set(schema["properties"])


# ── Item 11: plugins are webhooks on hooks that fire ─────────────────────────


def test_plugin_create_accepts_only_webhooks_with_a_url_and_real_hooks() -> None:
    ok = PluginCreate(
        name="ticket",
        hooks=["on_guardrail_violation"],
        config={"url": "https://hooks.example.test/x"},
    )
    assert ok.plugin_type == "webhook"
    for bad in (
        {"plugin_type": "transformer"},
        {"hooks": ["pre_gateway"]},
        {"hooks": []},
        {"config": {}},
        {"config": {"url": "ftp://x"}},
    ):
        body = {
            "name": "p",
            "hooks": ["on_approval_required"],
            "config": {"url": "https://h.test"},
        } | bad
        with pytest.raises(ValidationError):
            PluginCreate(**body)
    with pytest.raises(ValidationError):
        PluginUpdate(hooks=["on_run_complete"])
    assert PluginUpdate(is_active=False).config is None


def test_plugin_hooks_match_what_the_runtime_fires() -> None:
    import inspect

    src = inspect.getsource(plugin_runner.govern_tool_call)
    from runledger_api.schemas.plugins import PLUGIN_HOOKS

    for hook in PLUGIN_HOOKS:
        assert f'"{hook}"' in src, f"{hook} is accepted but never fired"


def test_seed_defaults_catalog_is_gone() -> None:
    assert "/plugins/seed-defaults" not in app.openapi()["paths"]


@pytest.mark.asyncio
async def test_legacy_plugin_types_are_skipped_not_faked() -> None:
    plugin = MagicMock(plugin_type="transformer", config={}, name="old")
    status, err, _ = await plugin_runner._run_plugin(plugin, "on_guardrail_violation", {})
    assert status == "skipped" and "only webhook" in (err or "")
