"""
Client for the external context-compiler service (Phase 2, Headroom stage in W4).

Fail-open by design: any error returns the original messages unchanged, so the gateway hot path
is never broken by the compiler being slow or down. Invoked only when the request opts in
(body.context_compiler), the route has context_compiler_enabled=True, or the request names a
Headroom mode in ``X-RunLedger-Headroom``.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from runledger_api.core.config import settings

log = logging.getLogger(__name__)

_SVC_URL = os.getenv("CONTEXT_COMPILER_SVC_URL", "").rstrip("/")
# 5 s default: the compiler sits on the hot path and fails open (review cd:gw-perf). The
# headroom stage's own deadline (HEADROOM_DEADLINE_MS, 2 s) is well under it.
_TIMEOUT = float(os.getenv("CONTEXT_COMPILER_TIMEOUT_SECONDS", "5"))

#: Stage switches sent when only Headroom was asked for (``X-RunLedger-Headroom`` on a
#: route without the compiler): every other stage stays off.
HEADROOM_ONLY_STAGES = {
    "memory": False,
    "skills": False,
    "tools": False,
    "dedup": False,
    "rerank": False,
    "compaction": False,
}


def enabled() -> bool:
    return bool(_SVC_URL)


async def compile_messages(
    messages: list[dict[str, Any]],
    config: dict[str, Any] | None,
    workspace: str | None = None,
    tools: list[dict[str, Any]] | None = None,
    *,
    session_id: str | None = None,
    model: str | None = None,
    headroom_override: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None, dict[str, Any] | None]:
    """
    Return (compiled_messages, filtered_tools, token_report). filtered_tools is the request's
    tools when the compiler didn't change the tool set. token_report carries the per-stage
    savings and, when the headroom stage ran, ``token_report["headroom"]``. On any failure
    returns the originals and a None report. Never raises.
    """
    if not _SVC_URL:
        return messages, tools, None
    try:
        payload: dict[str, Any] = {"messages": messages}
        if config:
            payload["config"] = config
        if workspace:
            payload["workspace"] = workspace
        if tools:
            payload["tools"] = tools
        if session_id:
            payload["session_id"] = session_id[:512]
        if model:
            payload["model"] = model
        if headroom_override:
            payload["headroom_override"] = headroom_override
        async with httpx.AsyncClient(
            timeout=_TIMEOUT, headers=settings.internal_service_headers
        ) as client:
            resp = await client.post(f"{_SVC_URL}/compile", json=payload)
            resp.raise_for_status()
            data = resp.json()
        compiled = data.get("messages")
        if isinstance(compiled, list) and compiled:
            new_tools = data.get("tools")  # None if unchanged
            report = data.get("token_report")
            if isinstance(report, dict) and data.get("deprecations"):
                report = {**report, "deprecations": list(data["deprecations"])}
            return (
                compiled,
                (new_tools if new_tools is not None else tools),
                report if isinstance(report, dict) else None,
            )
    except Exception as exc:  # noqa: BLE001 — fail-open
        log.warning("context_compiler_skipped error=%s", str(exc))
    return messages, tools, None
