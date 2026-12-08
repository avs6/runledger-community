"""Org/access-group scoped summary, savings, optimization opportunities and trends."""

from __future__ import annotations

from runledger_api.services.observe import (
    UsageBucket,
    allowed_scopes,
    compute_summary,
    distinct_runs,
    resolve_access_group,
    run_access_clauses,
    spend_by_model_rows,
    usage_buckets,
)

from ._shared import *  # noqa: F403

# ── Phase 3: Scoped summary ─────────────────────────────────────────────────


@router.get("/scoped-summary", response_model=ScopedSummary)
async def scoped_summary(
    workspace: Annotated[Workspace, Depends(get_current_workspace)],
    user: Annotated[Any, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    scope: Annotated[str, Query(pattern="^(workspace|org|platform)$")] = "workspace",
    from_dt: Annotated[str | None, Query(alias="from")] = None,
    to_dt: Annotated[str | None, Query(alias="to")] = None,
    access_group_id: Annotated[uuid.UUID | None, Query()] = None,
) -> ScopedSummary:
    """Summary with workspace/org/platform scope, including savings, intents, and top models."""
    t_from = _parse_dt(from_dt, _default_from())
    t_to = _parse_dt(to_dt, _default_to())
    if access_group_id is not None and scope != "workspace":
        raise HTTPException(
            http_status.HTTP_422_UNPROCESSABLE_ENTITY,
            "access_group_id is only supported for workspace scope",
        )
    ws_ids = await _resolve_scoped_workspace_ids(scope, workspace, user, db)
    access = await resolve_access_group(db, workspace.id, access_group_id)

    # KPIs come from the one summary service; the previous period uses the same
    # access-group filters (review O-06, O-14).
    kpi = await compute_summary(db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to, access=access)

    intent_rows = (
        await db.execute(
            select(
                AgentRun.intent,
                func.count(AgentRun.id).label("cnt"),
                func.coalesce(func.sum(AgentRun.total_cost_usd), Decimal(0)).label("cost"),
            )
            .where(
                AgentRun.workspace_id.in_(ws_ids),
                AgentRun.started_at >= t_from,
                AgentRun.started_at < t_to,
                AgentRun.intent.isnot(None),
                *run_access_clauses(access, ws_ids),
            )
            .group_by(AgentRun.intent)
            .order_by(func.count(AgentRun.id).desc())
            .limit(10)
        )
    ).all()

    # Top models from the hourly rollup plus the raw tail (review O-16).
    model_rows = (
        await spend_by_model_rows(db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to, access=access)
    )[:10]

    return ScopedSummary(
        scope=scope,
        total_cost_usd=kpi.total_cost_usd,
        total_savings_usd=kpi.total_savings_usd,
        total_input_tokens=kpi.total_input_tokens,
        total_output_tokens=kpi.total_output_tokens,
        run_count=kpi.run_count,
        call_count=kpi.call_count,
        workspace_count=len(ws_ids),
        active_users=kpi.active_users,
        avg_cost_per_run=kpi.total_cost_usd / kpi.run_count if kpi.run_count > 0 else None,
        success_rate=kpi.success_rate,
        succeeded_runs=kpi.succeeded_runs,
        finished_runs=kpi.finished_runs,
        prev_cost_usd=kpi.prev_cost_usd,
        allowed_scopes=await allowed_scopes(workspace, user, db),
        top_intents=[
            IntentCount(intent=r.intent, count=r.cnt, cost_usd=r.cost) for r in intent_rows
        ],
        top_models=[
            ModelSpend(
                provider=r.provider,
                model=r.model,
                cost_usd=r.cost_usd,
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                call_count=r.call_count,
            )
            for r in model_rows
        ],
        cost_delta_pct=kpi.cost_delta_pct,
    )


# ── Phase 3: Savings analytics ──────────────────────────────────────────────


@router.get("/savings", response_model=SavingsResponse)
async def savings_analytics(
    workspace: Annotated[Workspace, Depends(get_current_workspace)],
    db: Annotated[AsyncSession, Depends(get_db)],
    from_dt: Annotated[str | None, Query(alias="from")] = None,
    to_dt: Annotated[str | None, Query(alias="to")] = None,
    api_key_id: Annotated[uuid.UUID | None, Query()] = None,
) -> SavingsResponse:
    """Savings breakdown by category and over time, plus the Headroom savings recorded
    per gateway request (``headroom``, measured token counts, not modelled)."""
    t_from = _parse_dt(from_dt, _default_from())
    t_to = _parse_dt(to_dt, _default_to())

    base = [
        ProviderCall.workspace_id == workspace.id,
        ProviderCall.created_at >= t_from,
        ProviderCall.created_at < t_to,
        ProviderCall.status == "success",
    ]
    if api_key_id is not None:
        base.append(ProviderCall.api_key_id == api_key_id)

    totals = (
        await db.execute(
            select(
                func.coalesce(func.sum(ProviderCall.savings_usd), Decimal(0)).label("savings"),
                func.coalesce(func.sum(ProviderCall.baseline_cost_usd), Decimal(0)).label(
                    "baseline"
                ),
                billable_cost_sum().label("actual"),
            ).where(*base)
        )
    ).one()

    by_cat = (
        await db.execute(
            select(
                ProviderCall.savings_category,
                func.coalesce(func.sum(ProviderCall.savings_usd), Decimal(0)).label("savings"),
                func.count(ProviderCall.id).label("calls"),
            )
            .where(*base, ProviderCall.savings_category.isnot(None))
            .group_by(ProviderCall.savings_category)
            .order_by(func.sum(ProviderCall.savings_usd).desc())
        )
    ).all()

    # Build the bucket once: separate date_trunc() calls bind 'day' as separate
    # parameters, and Postgres then rejects the GROUP BY.
    day_col = func.date_trunc("day", ProviderCall.created_at).label("day")
    timeline = (
        await db.execute(
            select(
                day_col,
                func.coalesce(func.sum(ProviderCall.savings_usd), Decimal(0)).label("savings"),
                func.coalesce(func.sum(ProviderCall.baseline_cost_usd), Decimal(0)).label(
                    "baseline"
                ),
                func.coalesce(func.sum(ProviderCall.cost_usd), Decimal(0)).label("actual"),
            )
            .where(*base)
            .group_by(day_col)
            .order_by(day_col)
        )
    ).all()

    savings_rate = None
    if totals.baseline > 0:
        savings_rate = totals.savings / totals.baseline * Decimal(100)

    from runledger_api.services.headroom_recorded import recorded_savings  # noqa: PLC0415

    headroom = await recorded_savings(db, workspace.id, t_from, t_to, api_key_id=api_key_id)

    return SavingsResponse(
        headroom=headroom,
        total_savings_usd=totals.savings,
        total_baseline_usd=totals.baseline,
        total_actual_usd=totals.actual,
        savings_rate_pct=savings_rate,
        by_category=[
            SavingsByCategory(
                category=r.savings_category, savings_usd=r.savings, call_count=r.calls
            )
            for r in by_cat
        ],
        timeline=[
            SavingsTimeline(
                period=str(r.day),
                savings_usd=r.savings,
                baseline_cost_usd=r.baseline,
                actual_cost_usd=r.actual,
            )
            for r in timeline
        ],
    )


# ── Phase 3: Optimization opportunities ─────────────────────────────────────


@router.get("/optimization-opportunities", response_model=OptimizationOpportunitiesResponse)
async def optimization_opportunities(
    workspace: Annotated[Workspace, Depends(get_current_workspace)],
    db: Annotated[AsyncSession, Depends(get_db)],
    from_dt: Annotated[str | None, Query(alias="from")] = None,
    to_dt: Annotated[str | None, Query(alias="to")] = None,
) -> OptimizationOpportunitiesResponse:
    """Optimization opportunities from the Flywheel (review B-20).

    One engine: each item is a pending Flywheel recommendation learned from observed
    cost and quality, applied with ``POST /gateway/flywheel/recommendations/{id}/apply``.
    ``from``/``to`` are accepted for compatibility; the Flywheel's own lookback
    window applies.
    """
    from runledger_api.services.optimization import flywheel_opportunities  # noqa: PLC0415

    del from_dt, to_dt
    rows = await flywheel_opportunities(db, workspace.id)
    opportunities = [OptimizationOpportunity(**r) for r in rows]
    total_potential = sum((o.potential_savings_usd for o in opportunities), Decimal(0))
    return OptimizationOpportunitiesResponse(
        items=opportunities, total_potential_savings_usd=total_potential
    )


# ── Phase 3: Trends ─────────────────────────────────────────────────────────


async def build_trends(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    granularity: str,
    t_from: datetime,
    t_to: datetime,
    *,
    use_rollup: bool = True,
) -> TrendsResponse:
    """Trends from the hourly rollup plus the raw edges (review O-16).

    Cost, calls, tokens, savings and mean latency come from ``usage_buckets``; run counts
    are distinct, so they are counted from raw calls. ``use_rollup=False`` is the
    all-raw reference the parity test compares against."""
    duration = t_to - t_from
    trunc = {"hourly": "hour", "daily": "day", "weekly": "week"}[granularity]
    ws_ids = [workspace_id]

    buckets = await usage_buckets(
        db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to, group_by=trunc, use_rollup=use_rollup
    )
    runs_by_period = await distinct_runs(
        db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to, period=trunc
    )
    cur = (
        await usage_buckets(
            db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to, use_rollup=use_rollup
        )
    ).get(None, UsageBucket())
    cur_runs = (await distinct_runs(db, workspace_ids=ws_ids, t_from=t_from, t_to=t_to)).get(
        None, 0
    )
    prev = (
        await usage_buckets(
            db,
            workspace_ids=ws_ids,
            t_from=t_from - duration,
            t_to=t_from,
            use_rollup=use_rollup,
        )
    ).get(None, UsageBucket())
    prev_runs = (
        await distinct_runs(db, workspace_ids=ws_ids, t_from=t_from - duration, t_to=t_from)
    ).get(None, 0)

    def _pct(cur_val: Decimal, prev_val: Decimal) -> Decimal | None:
        if prev_val and prev_val > 0:
            return (cur_val - prev_val) / prev_val * Decimal(100)
        return None

    def _metric(name: str, current: Decimal, previous: Decimal) -> TrendMetric:
        return TrendMetric(
            name=name, current=current, previous=previous, change_pct=_pct(current, previous)
        )

    return TrendsResponse(
        points=[
            TrendPoint(
                period=str(period),
                cost_usd=b.cost_usd,
                run_count=runs_by_period.get(period, 0),
                call_count=b.call_count,
                tokens=b.tokens,
                avg_latency_ms=(
                    Decimal(str(round(b.avg_latency_ms, 1))) if b.avg_latency_ms else None
                ),
                savings_usd=b.savings_usd,
            )
            for period, b in sorted(buckets.items())
        ],
        metrics=[
            _metric("cost_usd", cur.cost_usd, prev.cost_usd),
            _metric("run_count", Decimal(cur_runs), Decimal(prev_runs)),
            _metric("call_count", Decimal(cur.call_count), Decimal(prev.call_count)),
            _metric("savings_usd", cur.savings_usd, prev.savings_usd),
        ],
        granularity=granularity,
    )


@router.get("/trends", response_model=TrendsResponse)
async def trends(
    workspace: Annotated[Workspace, Depends(get_current_workspace)],
    db: Annotated[AsyncSession, Depends(get_db)],
    granularity: Annotated[str, Query(pattern="^(hourly|daily|weekly)$")] = "daily",
    from_dt: Annotated[str | None, Query(alias="from")] = None,
    to_dt: Annotated[str | None, Query(alias="to")] = None,
) -> TrendsResponse:
    """Cost, usage, and savings trends over time with period-over-period comparison."""
    t_from = _parse_dt(from_dt, _default_from())
    t_to = _parse_dt(to_dt, _default_to())
    return await build_trends(db, workspace.id, granularity, t_from, t_to)
