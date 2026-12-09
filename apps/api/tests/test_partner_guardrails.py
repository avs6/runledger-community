"""Partner guardrails are called in the request path (Wave 5.5 #15).

Each enforced provider's adapter speaks its documented API (mocked here with an httpx
transport); a partner that can't answer follows its fallback_action; non-enforced
providers are never called."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from runledger_api.services import partner_guardrails as pgs


def _partner(provider: str, **kw: Any) -> SimpleNamespace:
    base = {
        "id": uuid.uuid4(),
        "provider": provider,
        "name": f"{provider}-check",
        "endpoint_url": None,
        "credentials": {"api_key": "sk-test"},
        "config": {},
        "timeout_ms": 1000,
        "fallback_action": "allow",
    }
    return SimpleNamespace(**{**base, **kw})


class Recorder(list[httpx.Request]):
    """The requests partner calls sent; ``handler`` answers them."""

    handler: Any = None


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    """Route partner calls to a handler set per test; returns the requests seen."""
    seen = Recorder()

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return seen.handler(request)

    async def no_egress(_url: str) -> None:
        return None

    monkeypatch.setattr(pgs, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(pgs, "_check_egress", no_egress)
    return seen


def _respond(seen: Recorder, fn: Any) -> None:
    seen.handler = fn


@pytest.mark.asyncio
async def test_openai_moderation_blocks_flagged_input(transport: Recorder) -> None:
    _respond(
        transport,
        lambda r: httpx.Response(
            200,
            json={"results": [{"flagged": True, "categories": {"violence": True, "hate": False}}]},
        ),
    )
    verdict = await pgs.call_partner(_partner("openai_moderation"), ["bad text"])
    assert verdict.decision == "block" and "violence" in (verdict.reason or "")
    req = transport[0]
    assert str(req.url) == "https://api.openai.com/v1/moderations"
    assert req.headers["authorization"] == "Bearer sk-test"
    assert json.loads(req.content)["input"] == ["bad text"]


@pytest.mark.asyncio
async def test_lakera_allows_clean_text(transport: Recorder) -> None:
    _respond(transport, lambda r: httpx.Response(200, json={"flagged": False}))
    verdict = await pgs.call_partner(
        _partner("lakera", config={"project_id": "project-1"}), ["hello"]
    )
    assert verdict.decision == "allow"
    body = json.loads(transport[0].content)
    assert str(transport[0].url) == "https://api.lakera.ai/v2/guard"
    assert body == {"messages": [{"role": "user", "content": "hello"}], "project_id": "project-1"}


@pytest.mark.asyncio
async def test_presidio_blocks_or_redacts(transport: Recorder) -> None:
    text = "mail jane@example.com now"
    _respond(
        transport,
        lambda r: httpx.Response(
            200, json=[{"entity_type": "EMAIL_ADDRESS", "start": 5, "end": 21, "score": 1.0}]
        ),
    )
    blocked = await pgs.call_partner(
        _partner("presidio", endpoint_url="http://presidio:3000/", credentials={}), [text]
    )
    assert blocked.decision == "block" and "EMAIL_ADDRESS" in (blocked.reason or "")
    assert str(transport[0].url) == "http://presidio:3000/analyze"
    assert "authorization" not in transport[0].headers
    redacted = await pgs.call_partner(
        _partner(
            "presidio",
            endpoint_url="http://presidio:3000",
            credentials={},
            config={"action": "redact", "entities": ["EMAIL_ADDRESS"]},
        ),
        [text],
    )
    assert redacted.decision == "modify" and redacted.texts == ["mail <EMAIL_ADDRESS> now"]
    assert json.loads(transport[1].content)["entities"] == ["EMAIL_ADDRESS"]


@pytest.mark.asyncio
async def test_guardrails_ai_needs_a_guard_and_reads_validation(
    transport: Recorder,
) -> None:
    _respond(transport, lambda r: httpx.Response(200, json={"validationPassed": False}))
    p = _partner("guardrails_ai", endpoint_url="http://guards:8000", config={"guard_name": "pii"})
    verdict = await pgs.call_partner(p, ["a", "b"])
    assert verdict.decision == "block"
    assert str(transport[0].url) == "http://guards:8000/guards/pii/validate"
    assert json.loads(transport[0].content) == {"llmOutput": "a\n\nb"}
    with pytest.raises(pgs.PartnerError, match="guard_name"):
        await pgs.call_partner(_partner("guardrails_ai", endpoint_url="http://guards:8000"), ["a"])


@pytest.mark.asyncio
async def test_unavailable_partner_follows_fallback(transport: Recorder) -> None:
    _respond(transport, lambda r: httpx.Response(503, json={}))
    allow, err = await pgs.evaluate_partner(_partner("lakera"), ["x"])
    assert allow.decision == "allow" and err == "partner unavailable: HTTP 503"
    block, err = await pgs.evaluate_partner(_partner("lakera", fallback_action="block"), ["x"])
    assert block.decision == "block" and "fallback: block" in (block.reason or "")


@pytest.mark.asyncio
async def test_missing_key_or_endpoint_is_unavailable(transport: Recorder) -> None:
    _respond(transport, lambda r: httpx.Response(200, json={}))
    _, err = await pgs.evaluate_partner(_partner("openai_moderation", credentials={}), ["x"])
    assert err and "api_key" in err
    _, err = await pgs.evaluate_partner(_partner("presidio"), ["x"])
    assert err and "endpoint_url" in err
    assert transport == []  # nothing was sent


@pytest.mark.asyncio
async def test_not_enforced_providers_are_never_called(transport: Recorder) -> None:
    for provider in ("bedrock", "google_model_armor", "prompt_security", "lasso"):
        assert not pgs.is_enforced(provider)
        with pytest.raises(pgs.PartnerError, match="not enforced"):
            await pgs.call_partner(_partner(provider, endpoint_url="https://x.example"), ["x"])
    assert transport == []


@pytest.mark.asyncio
async def test_private_endpoint_is_refused_by_egress(monkeypatch: pytest.MonkeyPatch) -> None:
    pgs._egress_cache.clear()
    monkeypatch.setattr(pgs.egress.settings, "egress_allow_private", False)
    monkeypatch.setattr(pgs.egress.settings, "egress_private_allowlist", "")
    with pytest.raises(pgs.PartnerError, match="private or internal"):
        await pgs.call_partner(
            _partner("presidio", endpoint_url="http://127.0.0.1:3000", credentials={}), ["x"]
        )
