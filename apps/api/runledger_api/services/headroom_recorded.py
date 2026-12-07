"""
Headroom savings as recorded (Wave 4, W4-C): read side of the ``gateway_requests``
Headroom columns, and the route "preview on a sample request".

W4-A owns the runtime: the compiler stage, the migration that adds the columns
(``headroom_status``, ``headroom_reason``, ``headroom_mode``, ``headroom_tokens_before``,
``headroom_tokens_after``, ``headroom_tokens_saved``, ``headroom_cost_saved_usd``) and the
decision trace. This module only reads them. Until the columns exist on the model every
reader returns empty results instead of failing, so the FinOps page and the request
explorer keep working on a database without them.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.models.gateway import GatewayRequest
from runledger_api.schemas.analytics import (
    HeadroomRecordedSavings,
    HeadroomSavingsByMode,
    HeadroomSavingsTimeline,
)
from runledger_api.schemas.gateway import GatewayRouteHeadroomPreview
from runledger_api.services import context_compiler

log = logging.getLogger(__name__)

STATUSES = ("applied", "skipped", "failed_open")
MODES = ("cache", "token", "agent")
# The shared W4 contract for context_compiler_config.headroom.
DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "mode": "cache",
    "kompress": True,
    "compressors": None,
    "protect_recent_turns": 2,
    "min_tokens": 500,
    "lossless_only": False,
    "verbosity_steering": False,
}


def available() -> bool:
    """True once W4-A's columns are on the ``GatewayRequest`` model."""
    return hasattr(GatewayRequest, "headroom_status")


def col(name: str) -> Any:
    """A Headroom column of ``gateway_requests`` (call only when ``available()``)."""
    return getattr(GatewayRequest, f"headroom_{name}")


def normalise_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Fill the contract defaults and coerce types; unknown keys are kept as given."""
    cfg = {**DEFAULTS, **(raw or {})}
    cfg["enabled"] = bool(cfg["enabled"])
    if cfg["mode"] not in MODES:
        cfg["mode"] = "cache"
    for key in ("kompress", "lossless_only", "verbosity_steering"):
        cfg[key] = bool(cfg[key])
    for key, floor in (("protect_recent_turns", 0), ("min_tokens", 0)):
        try:
            cfg[key] = max(floor, int(cfg[key]))
        except (TypeError, ValueError):
            cfg[key] = DEFAULTS[key]
    return cfg


# ── FinOps: recorded savings ────────────────────────────────────────────────────


async def recorded_savings(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    t_from: datetime,
    t_to: datetime,
    *,
    api_key_id: uuid.UUID | None = None,
) -> HeadroomRecordedSavings:
    """Totals, per-mode and per-day Headroom savings over the window, from the recorded
    per-request columns. Empty before the columns exist."""
    if not available():
        return HeadroomRecordedSavings()
    where = [
        GatewayRequest.workspace_id == workspace_id,
        GatewayRequest.created_at >= t_from,
        GatewayRequest.created_at < t_to,
        col("status").is_not(None),
    ]
    if api_key_id is not None:
        where.append(GatewayRequest.api_key_id == api_key_id)
    applied = col("status") == "applied"

    def _sum(c: Any) -> Any:
        return func.coalesce(func.sum(c).filter(applied), 0)

    totals = (
        await db.execute(
            select(
                _sum(col("tokens_before")).label("before"),
                _sum(col("tokens_after")).label("after"),
                _sum(col("tokens_saved")).label("saved"),
                _sum(col("cost_saved_usd")).label("cost"),
                func.count().filter(applied).label("applied"),
                func.count().filter(col("status") == "skipped").label("skipped"),
                func.count().filter(col("status") == "failed_open").label("failed_open"),
            ).where(*where)
        )
    ).one()
    by_mode = (
        await db.execute(
            select(
                col("mode").label("mode"),
                func.count().label("n"),
                func.coalesce(func.sum(col("tokens_saved")), 0).label("saved"),
                func.coalesce(func.sum(col("cost_saved_usd")), 0).label("cost"),
            )
            .where(*where, applied)
            .group_by(col("mode"))
            .order_by(func.sum(col("tokens_saved")).desc())
        )
    ).all()
    day = func.date_trunc("day", GatewayRequest.created_at).label("day")
    timeline = (
        await db.execute(
            select(
                day,
                func.coalesce(func.sum(col("tokens_saved")), 0).label("saved"),
                func.coalesce(func.sum(col("cost_saved_usd")), 0).label("cost"),
            )
            .where(*where, applied)
            .group_by(day)
            .order_by(day)
        )
    ).all()
    return HeadroomRecordedSavings(
        tokens_before=int(totals.before or 0),
        tokens_after=int(totals.after or 0),
        tokens_saved=int(totals.saved or 0),
        cost_saved_usd=Decimal(str(totals.cost or 0)),
        requests_applied=int(totals.applied or 0),
        requests_skipped=int(totals.skipped or 0),
        requests_failed_open=int(totals.failed_open or 0),
        by_mode=[
            HeadroomSavingsByMode(
                mode=r.mode or "unknown",
                requests=int(r.n),
                tokens_saved=int(r.saved or 0),
                cost_saved_usd=Decimal(str(r.cost or 0)),
            )
            for r in by_mode
        ],
        timeline=[
            HeadroomSavingsTimeline(
                period=str(r.day),
                tokens_saved=int(r.saved or 0),
                cost_saved_usd=Decimal(str(r.cost or 0)),
            )
            for r in timeline
        ],
    )


# ── Request explorer: per-run Headroom summary ──────────────────────────────────


def run_summary_subquery(workspace_id: uuid.UUID) -> Any | None:
    """One row per run: the Headroom outcome of the gateway request(s) that recorded it.

    Status is ``applied`` if any request applied it, else ``failed_open``, else ``skipped``;
    tokens and dollars are summed. None before the columns exist.
    """
    if not available():
        return None
    status_rank = func.max(
        case((col("status") == "applied", 3), (col("status") == "failed_open", 2), else_=1)
    )
    return (
        select(
            GatewayRequest.run_id.label("run_id"),
            status_rank.label("hr_rank"),
            func.max(col("mode")).label("hr_mode"),
            func.max(col("reason")).label("hr_reason"),
            func.sum(col("tokens_saved")).label("hr_tokens_saved"),
            func.sum(col("cost_saved_usd")).label("hr_cost_saved_usd"),
        )
        .where(
            GatewayRequest.workspace_id == workspace_id,
            GatewayRequest.run_id.is_not(None),
            col("status").is_not(None),
        )
        .group_by(GatewayRequest.run_id)
        .subquery("hr")
    )


_RANK_TO_STATUS = {1: "skipped", 2: "failed_open", 3: "applied"}
STATUS_TO_RANK = {v: k for k, v in _RANK_TO_STATUS.items()}


def status_from_rank(rank: Any) -> str | None:
    try:
        return _RANK_TO_STATUS.get(int(rank)) if rank else None
    except (TypeError, ValueError):
        return None


# ── Route preview on a sample request ───────────────────────────────────────────


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def preview(
    messages: list[dict[str, Any]],
    compiler_config: dict[str, Any] | None,
    headroom_override: dict[str, Any] | None,
    *,
    workspace: str,
    input_rate_per_1m: Decimal | None,
) -> GatewayRouteHeadroomPreview:
    """Run the sample through the context compiler with the Headroom config and report
    the decision's ``headroom`` object and the token counts. Never raises.

    Reads ``token_report.headroom`` (``{status, mode, reason, tokens_before,
    tokens_after, tokens_saved}``) from W4-A's compiler, falling back to the report's
    ``before``/``after`` totals.
    """
    hr_cfg = normalise_config(
        headroom_override
        if headroom_override is not None
        else (compiler_config or {}).get("headroom")
    )
    cfg = {**(compiler_config or {}), "headroom": hr_cfg}
    if not hr_cfg["enabled"]:
        return GatewayRouteHeadroomPreview(
            status="skipped", mode=hr_cfg["mode"], reason="disabled", config=hr_cfg
        )
    if not context_compiler.enabled():
        return GatewayRouteHeadroomPreview(
            status="skipped",
            mode=hr_cfg["mode"],
            reason="compiler_unavailable",
            config=hr_cfg,
        )
    _, _, report = await context_compiler.compile_messages(messages, cfg, workspace=workspace)
    if not isinstance(report, dict):
        return GatewayRouteHeadroomPreview(
            status="failed_open", mode=hr_cfg["mode"], reason="compiler_error", config=hr_cfg
        )
    hr = report.get("headroom") if isinstance(report.get("headroom"), dict) else {}
    before = _int(hr.get("tokens_before")) if hr else None
    after = _int(hr.get("tokens_after")) if hr else None
    if before is None:
        before = _int(report.get("before"))
    if after is None:
        after = _int(report.get("after"))
    saved = _int(hr.get("tokens_saved")) if hr else None
    if saved is None:
        saved = max(0, (before or 0) - (after or 0)) if before is not None else 0
    cost = (
        (Decimal(saved) * input_rate_per_1m / Decimal(1_000_000)).quantize(Decimal("0.00000001"))
        if input_rate_per_1m is not None
        else None
    )
    status = str(hr.get("status") or ("applied" if saved > 0 else "skipped"))
    return GatewayRouteHeadroomPreview(
        status=status if status in STATUSES else "skipped",
        mode=str(hr.get("mode") or hr_cfg["mode"]),
        reason=hr.get("reason") or (None if saved > 0 else "no_savings"),
        tokens_before=before,
        tokens_after=after,
        tokens_saved=saved,
        cost_saved_usd=cost,
        config=hr_cfg,
    )
