"""Partner guardrails in the request path (Wave 5.5 #15).

A partner guardrail sends the request's text (or the model's answer) to an external
checker and turns its verdict into a guardrail decision. They run in the same stage as
custom and built-in rules (``guardrails.evaluate_guardrails``), in one priority order,
and write the same guardrail events.

Enforced providers, each with its documented HTTP API:

- ``openai_moderation``: ``POST {endpoint}/v1/moderations`` (default endpoint
  ``https://api.openai.com``, credential ``api_key``, config ``model``). Blocks when any
  input is flagged.
- ``lakera``: ``POST {endpoint}/v2/guard`` (default ``https://api.lakera.ai``, credential
  ``api_key``, config ``project_id``). Blocks when ``flagged``.
- ``presidio``: the analyzer's ``POST {endpoint}/analyze`` (endpoint required; config
  ``language``, ``entities``, ``score_threshold``, ``action``). ``action: "block"`` (the
  default) blocks on any finding; ``"redact"`` replaces each finding with
  ``<ENTITY_TYPE>`` and lets the request through modified.
- ``guardrails_ai``: a Guardrails server's ``POST {endpoint}/guards/{guard}/validate``
  (endpoint and config ``guard_name`` required, optional credential ``api_key``). Blocks
  when ``validationPassed`` is false.

``bedrock``, ``google_model_armor``, ``prompt_security`` and ``lasso`` can be stored but
are not called (they need cloud-signed requests or APIs RunLedger doesn't speak yet); the
API reports them with ``enforced: false``, and the gateway skips them.

A partner that times out, errors or isn't configured follows its ``fallback_action``:
``allow`` lets the request through and records the error on the event; ``block`` blocks.
Every endpoint passes the egress check (``services.egress``): private addresses need
``EGRESS_PRIVATE_ALLOWLIST``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import structlog

from runledger_api.services import egress

log = structlog.get_logger()

ENFORCED_PROVIDERS: frozenset[str] = frozenset(
    {"openai_moderation", "lakera", "presidio", "guardrails_ai"}
)
DEFAULT_ENDPOINTS = {
    "openai_moderation": "https://api.openai.com",
    "lakera": "https://api.lakera.ai",
}

_client: httpx.AsyncClient | None = None
# url -> (checked_at, error or None): the egress check resolves DNS, so it is cached.
_egress_cache: dict[str, tuple[float, str | None]] = {}
_EGRESS_TTL_S = 60.0


class PartnerError(Exception):
    """The partner could not give a verdict (message is safe to record)."""


class Verdict:
    """What the partner said: allow, block (with a reason) or modify (new texts)."""

    __slots__ = ("decision", "reason", "texts")

    def __init__(self, decision: str, reason: str | None = None, texts: list[str] | None = None):
        self.decision = decision
        self.reason = reason
        self.texts = texts


def is_enforced(provider: str) -> bool:
    return provider in ENFORCED_PROVIDERS


def _http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(limits=httpx.Limits(max_connections=100))
    return _client


def endpoint_for(provider: str, endpoint_url: str | None) -> str | None:
    url = (endpoint_url or "").strip() or DEFAULT_ENDPOINTS.get(provider)
    return url.rstrip("/") if url else None


async def _check_egress(url: str) -> None:
    now = time.monotonic()
    cached = _egress_cache.get(url)
    if cached is None or now - cached[0] > _EGRESS_TTL_S:
        try:
            await asyncio.to_thread(egress.check_url, url)
            cached = (now, None)
        except egress.EgressBlocked as exc:
            cached = (now, str(exc))
        _egress_cache[url] = cached
    if cached[1]:
        raise PartnerError(cached[1])


def _bearer(credentials: dict[str, Any], required: bool) -> dict[str, str]:
    key = str(credentials.get("api_key") or "").strip()
    if not key:
        if required:
            raise PartnerError("credential 'api_key' is not set")
        return {}
    return {"Authorization": f"Bearer {key}"}


async def _post(url: str, body: dict[str, Any], headers: dict[str, str], timeout_s: float) -> Any:
    await _check_egress(url)
    try:
        resp = await _http().post(url, json=body, headers=headers, timeout=timeout_s)
    except httpx.TimeoutException as exc:
        raise PartnerError(f"timed out after {timeout_s * 1000:.0f} ms") from exc
    except httpx.HTTPError as exc:
        raise PartnerError(f"request failed: {type(exc).__name__}") from exc
    if resp.status_code >= 400:
        raise PartnerError(f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as exc:
        raise PartnerError("response is not JSON") from exc


async def _openai_moderation(base: str, p: Any, texts: list[str], timeout_s: float) -> Verdict:
    body: dict[str, Any] = {"input": texts}
    if (p.config or {}).get("model"):
        body["model"] = p.config["model"]
    data = await _post(
        f"{base}/v1/moderations", body, _bearer(p.credentials or {}, True), timeout_s
    )
    for result in data.get("results") or []:
        if result.get("flagged"):
            cats = sorted(k for k, v in (result.get("categories") or {}).items() if v)
            return Verdict("block", f"{p.name}: flagged ({', '.join(cats) or 'moderation'})")
    return Verdict("allow")


async def _lakera(base: str, p: Any, texts: list[str], timeout_s: float) -> Verdict:
    body: dict[str, Any] = {"messages": [{"role": "user", "content": t} for t in texts]}
    if (p.config or {}).get("project_id"):
        body["project_id"] = p.config["project_id"]
    data = await _post(f"{base}/v2/guard", body, _bearer(p.credentials or {}, True), timeout_s)
    if data.get("flagged"):
        return Verdict("block", f"{p.name}: flagged by Lakera Guard")
    return Verdict("allow")


async def _presidio(base: str, p: Any, texts: list[str], timeout_s: float) -> Verdict:
    cfg = p.config or {}
    action = str(cfg.get("action") or "block")
    found: set[str] = set()
    redacted: list[str] = []
    for text in texts:
        body: dict[str, Any] = {"text": text, "language": cfg.get("language") or "en"}
        if cfg.get("entities"):
            body["entities"] = list(cfg["entities"])
        if cfg.get("score_threshold") is not None:
            body["score_threshold"] = float(cfg["score_threshold"])
        results = await _post(
            f"{base}/analyze", body, _bearer(p.credentials or {}, False), timeout_s
        )
        if not isinstance(results, list):
            raise PartnerError("analyzer response is not a list")
        spans = sorted(
            (
                (int(r["start"]), int(r["end"]), str(r.get("entity_type") or "PII"))
                for r in results
                if isinstance(r, dict) and "start" in r and "end" in r
            ),
            reverse=True,
        )
        out = text
        for start, end, kind in spans:
            found.add(kind)
            out = out[:start] + f"<{kind}>" + out[end:]
        redacted.append(out)
    if not found:
        return Verdict("allow")
    kinds = ", ".join(sorted(found))
    if action == "redact":
        return Verdict("modify", f"{p.name}: redacted {kinds}", redacted)
    return Verdict("block", f"{p.name}: found {kinds}")


async def _guardrails_ai(base: str, p: Any, texts: list[str], timeout_s: float) -> Verdict:
    guard = str((p.config or {}).get("guard_name") or "").strip()
    if not guard:
        raise PartnerError("config 'guard_name' is not set")
    data = await _post(
        f"{base}/guards/{guard}/validate",
        {"llmOutput": "\n\n".join(texts)},
        _bearer(p.credentials or {}, False),
        timeout_s,
    )
    if data.get("validationPassed") is False:
        return Verdict("block", f"{p.name}: guard '{guard}' failed validation")
    return Verdict("allow")


_ADAPTERS = {
    "openai_moderation": _openai_moderation,
    "lakera": _lakera,
    "presidio": _presidio,
    "guardrails_ai": _guardrails_ai,
}


async def call_partner(p: Any, texts: list[str]) -> Verdict:
    """Ask the partner for a verdict; raises PartnerError when it can't give one."""
    adapter = _ADAPTERS.get(p.provider)
    if adapter is None:
        raise PartnerError(f"provider '{p.provider}' is not enforced")
    base = endpoint_for(p.provider, p.endpoint_url)
    if not base:
        raise PartnerError("endpoint_url is not set")
    texts = [t for t in texts if t] or [""]
    timeout_s = max(int(p.timeout_ms or 2000), 100) / 1000
    try:
        return await asyncio.wait_for(adapter(base, p, texts, timeout_s), timeout=timeout_s + 0.5)
    except TimeoutError as exc:
        raise PartnerError(f"timed out after {p.timeout_ms} ms") from exc


async def evaluate_partner(p: Any, texts: list[str]) -> tuple[Verdict, str | None]:
    """The partner's verdict, or its fallback when it has none: (verdict, error)."""
    try:
        return await call_partner(p, texts), None
    except PartnerError as exc:
        error = f"partner unavailable: {exc}"
        log.warning(
            "partner_guardrail_unavailable", partner=str(p.id), provider=p.provider, error=str(exc)
        )
        if p.fallback_action == "block":
            return Verdict("block", f"{p.name}: {error} (fallback: block)"), error
        return Verdict("allow", f"{error} (fallback: allow)"), error
