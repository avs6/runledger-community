"""reasoning_effort only reaches models that accept it, on the direct provider path too."""

from types import SimpleNamespace

from runledger_api.routers.gateway_shared import _runtime_request_body
from runledger_api.schemas.gateway import GatewayCompletionRequest


def _body() -> GatewayCompletionRequest:
    return GatewayCompletionRequest(model="smart", messages=[{"role": "user", "content": "hi"}])


def test_reasoning_effort_dropped_for_a_plain_model() -> None:
    # Ollama rejects reasoning_effort for models without thinking ("does not support
    # thinking"); intelligent routing's reasoning tier must not break the call.
    route = SimpleNamespace(target_model="llama3.2:3b")
    payload = _runtime_request_body(
        body=_body(),
        route=route,
        messages=[],
        tools=None,
        reasoning_effort="high",  # type: ignore[arg-type]
    )
    assert payload["reasoning_effort"] is None


def test_reasoning_effort_kept_for_a_reasoning_model() -> None:
    route = SimpleNamespace(target_model="o3-mini")
    payload = _runtime_request_body(
        body=_body(),
        route=route,
        messages=[],
        tools=None,
        reasoning_effort="high",  # type: ignore[arg-type]
    )
    assert payload["reasoning_effort"] == "high"
