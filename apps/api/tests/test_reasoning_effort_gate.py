"""Intelligent routing's reasoning level reaches only models that accept it; explicit levels always pass."""

from runledger_api.routers.gateway_runtime import _router_reasoning_for_route


def test_router_level_dropped_for_a_plain_model() -> None:
    # Ollama rejects reasoning_effort for models without thinking ("does not support thinking").
    assert _router_reasoning_for_route("high", from_router=True, target_model="llama3.2:3b") is None


def test_router_level_kept_for_a_reasoning_model() -> None:
    assert _router_reasoning_for_route("high", from_router=True, target_model="o3-mini") == "high"


def test_explicit_level_always_sent() -> None:
    # Callers turn thinking off on local thinking models with "none"; that must reach them.
    assert _router_reasoning_for_route("none", from_router=False, target_model="qwen3:4b") == "none"
    assert _router_reasoning_for_route(None, from_router=False, target_model="qwen3:4b") is None
