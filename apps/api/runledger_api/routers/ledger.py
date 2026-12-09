"""
Ledger endpoints — tamper-evident daily snapshots.

Prefix: /ledger

Platform view (platform admins; the current workspace)
------------------------------------------------------
GET  /ledger/snapshots                        List the workspace's snapshots
GET  /ledger/closure-summary                  Closure evidence for the workspace
POST /ledger/snapshots/generate               Seal yesterday's snapshot (immutable once sealed)
POST /ledger/snapshots/{snapshot_date}/anchor Write a sealed snapshot's hash off-box
POST /ledger/snapshots/{snapshot_date}/timestamp  Get an RFC 3161 trusted timestamp
GET  /ledger/snapshots/{snapshot_date}/timestamp  Export it for offline verification
GET  /ledger/verify/{snapshot_date}           Verify integrity of a snapshot

Tenant view (review ui-fixes #11, Wave 3.5 #12; read-only)
----------------------------------------------------------
GET  /ledger/tenant/snapshots                        Snapshots across the caller's scope
GET  /ledger/tenant/anchor-status                    Seal / anchor coverage per workspace
GET  /ledger/tenant/verify/{workspace_id}/{date}     Verify one workspace's snapshot

Scope: org admins, managers, auditors and billing admins see every workspace in their
org; a workspace admin sees the workspaces they administer; anyone else gets 403.
Sealing and anchoring stay platform-admin actions: the daily worker seals and anchors
every workspace, so tenants read and verify, they don't write.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import require_platform_admin, require_user
from runledger_api.core.pagination import PageDep, paginate
from runledger_api.models.backup_ops import BackupTargetConfig
from runledger_api.models.ledger import LedgerSnapshot
from runledger_api.models.tenant import (
    MemberStatusEnum,
    TenantRoleEnum,
    TenantUser,
    User,
    Workspace,
    WorkspaceRoleEnum,
    WorkspaceUser,
)
from runledger_api.schemas.ledger import (
    LedgerAnchorStatus,
    LedgerClosureSummary,
    LedgerSnapshotList,
    LedgerSnapshotResponse,
    LedgerTimestampExport,
    LedgerVerifyResult,
    LedgerWorkspaceAnchorStatus,
    TenantLedgerSnapshot,
    TenantLedgerSnapshotList,
)
from runledger_api.services.ledger import (
    get_ledger_closure_summary,
    seal_snapshot,
    verify_snapshot,
)
from runledger_api.services.ledger_anchor import anchor_payload, anchor_snapshot, timestamp_snapshot

router = APIRouter(prefix="/ledger", tags=["ledger"])
log = structlog.get_logger()
DbDep = Annotated[AsyncSession, Depends(get_db)]
PlatformAdminDep = Annotated[tuple[Any, ...], Depends(require_platform_admin)]
UserDep = Annotated[tuple[Workspace, User], Depends(require_user)]

# Org roles that read every workspace's ledger in their org: the people who answer for
# spend (admins, managers, billing admins) and the ones who check it (auditors).
LEDGER_ORG_ROLES = frozenset(
    {
        TenantRoleEnum.org_admin,
        TenantRoleEnum.org_manager,
        TenantRoleEnum.org_billing_admin,
        TenantRoleEnum.org_auditor,
    }
)


def _snap_to_response(snap: LedgerSnapshot) -> LedgerSnapshotResponse:
    return LedgerSnapshotResponse(
        id=str(snap.id),
        workspace_id=str(snap.workspace_id),
        snapshot_date=snap.snapshot_date,
        total_cost_usd=snap.total_cost_usd,
        model_breakdown=snap.model_breakdown or {},
        call_count=snap.call_count,
        hash=snap.hash,
        key_id=str(snap.key_id),
        prev_hash=snap.prev_hash,
        entry_count=snap.entry_count,
        sealed_at=snap.sealed_at,
        anchor_uri=getattr(snap, "anchor_uri", None),
        anchored_at=getattr(snap, "anchored_at", None),
        anchor_locked=getattr(snap, "anchor_locked", None),
        tsa_time=getattr(snap, "tsa_time", None),
        tsa_url=getattr(snap, "tsa_url", None),
        tsa_signer=getattr(snap, "tsa_signer", None),
        created_at=snap.created_at,
    )


# ── GET /ledger/snapshots ─────────────────────────────────────────────────────


@router.get("/snapshots", response_model=LedgerSnapshotList)
async def list_snapshots(
    auth: PlatformAdminDep,
    db: DbDep,
    page: PageDep,
    response: Response,
) -> LedgerSnapshotList:
    workspace: Workspace = auth[0]
    snaps = await paginate(
        db,
        select(LedgerSnapshot)
        .where(LedgerSnapshot.workspace_id == workspace.id)
        .order_by(LedgerSnapshot.snapshot_date.desc(), LedgerSnapshot.id),
        page,
        response,
    )
    return LedgerSnapshotList(items=[_snap_to_response(s) for s in snaps])


@router.get("/closure-summary", response_model=LedgerClosureSummary)
async def get_closure_summary(
    auth: PlatformAdminDep,
    db: DbDep,
) -> LedgerClosureSummary:
    workspace: Workspace = auth[0]
    return await get_ledger_closure_summary(db, workspace.id)


# ── POST /ledger/snapshots/generate ──────────────────────────────────────────


@router.post("/snapshots/generate", response_model=LedgerSnapshotResponse)
async def generate_snapshot(
    auth: PlatformAdminDep,
    db: DbDep,
    response: Response,
    snapshot_date: date | None = None,
) -> LedgerSnapshotResponse:
    """Seal yesterday's (or ``snapshot_date``'s) snapshot.

    Sealed snapshots are immutable (review cd:M-02): if the day is already sealed the
    existing snapshot is returned with 200; a new seal returns 201.
    """
    workspace: Workspace = auth[0]
    day = snapshot_date or (datetime.now(UTC) - timedelta(days=1)).date()
    if day >= datetime.now(UTC).date():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Only past days can be sealed")
    snap, created = await seal_snapshot(db, workspace.id, day)
    await db.commit()
    # Anchor off-box right away when a backup target is configured (cd:M-02); the
    # daily worker retries anything left unanchored.
    if await anchor_snapshot(db, snap) == "anchored":
        await db.commit()
    # And externally, with a trusted timestamp, when LEDGER_TSA_URL is set (Wave 5.5 #17).
    if await timestamp_snapshot(db, snap) == "timestamped":
        await db.commit()
    await db.refresh(snap)
    response.status_code = 201 if created else 200
    return _snap_to_response(snap)


@router.post("/snapshots/{snapshot_date}/anchor", response_model=LedgerSnapshotResponse)
async def anchor_ledger_snapshot(
    snapshot_date: date,
    auth: PlatformAdminDep,
    db: DbDep,
) -> LedgerSnapshotResponse:
    """Write a sealed snapshot's hash to the workspace's backup bucket (Object Lock
    when the bucket supports it). 409 without a backup target, 502 if the write fails."""

    workspace: Workspace = auth[0]
    snap = (
        await db.execute(
            select(LedgerSnapshot).where(
                LedgerSnapshot.workspace_id == workspace.id,
                LedgerSnapshot.snapshot_date == snapshot_date,
            )
        )
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No snapshot for that day")
    outcome = await anchor_snapshot(db, snap)
    if outcome == "no_target":
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Configure a backup target (Settings → Backups) to anchor"
        )
    if outcome == "unsealed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Legacy snapshot without a seal")
    if outcome.startswith("failed"):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Anchor write {outcome}")
    await db.commit()
    await db.refresh(snap)
    return _snap_to_response(snap)


async def _own_snapshot(db: AsyncSession, workspace: Workspace, day: date) -> LedgerSnapshot:
    snap = (
        await db.execute(
            select(LedgerSnapshot).where(
                LedgerSnapshot.workspace_id == workspace.id,
                LedgerSnapshot.snapshot_date == day,
            )
        )
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No snapshot for that day")
    return snap


@router.post("/snapshots/{snapshot_date}/timestamp", response_model=LedgerSnapshotResponse)
async def timestamp_ledger_snapshot(
    snapshot_date: date,
    auth: PlatformAdminDep,
    db: DbDep,
) -> LedgerSnapshotResponse:
    """Get an RFC 3161 trusted timestamp for a sealed snapshot from ``LEDGER_TSA_URL``
    (Wave 5.5 #17). Idempotent: a timestamped snapshot is returned as it is. 409 when no
    TSA is configured or the snapshot is a legacy one, 502 when the TSA fails."""
    snap = await _own_snapshot(db, auth[0], snapshot_date)
    outcome = await timestamp_snapshot(db, snap)
    if outcome == "disabled":
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Set LEDGER_TSA_URL to a Time-Stamping Authority to timestamp"
        )
    if outcome == "unsealed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Legacy snapshot without a seal")
    if outcome.startswith("failed"):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Timestamp {outcome}")
    await db.commit()
    await db.refresh(snap)
    return _snap_to_response(snap)


@router.get("/snapshots/{snapshot_date}/timestamp", response_model=LedgerTimestampExport)
async def export_ledger_timestamp(
    snapshot_date: date,
    auth: PlatformAdminDep,
    db: DbDep,
) -> LedgerTimestampExport:
    """The timestamped payload and its RFC 3161 token, for offline verification:
    save ``payload_json`` and the decoded token, then
    ``openssl ts -verify -data payload.json -in token.tsr -token_in -CAfile tsa-ca.pem``.
    404 when the snapshot has no timestamp."""
    snap = await _own_snapshot(db, auth[0], snapshot_date)
    if not snap.tsa_token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This snapshot has no trusted timestamp")
    payload = anchor_payload(snap)
    payload_json = json.dumps(payload, sort_keys=True)
    return LedgerTimestampExport(
        snapshot_date=snap.snapshot_date,
        payload=payload,
        payload_json=payload_json,
        digest_sha256=hashlib.sha256(payload_json.encode()).hexdigest(),
        token_b64=snap.tsa_token,
        tsa_url=snap.tsa_url,
        tsa_time=snap.tsa_time,
        tsa_signer=snap.tsa_signer,
    )


# ── GET /ledger/verify/{snapshot_date} ────────────────────────────────────────


@router.get("/verify/{snapshot_date}", response_model=LedgerVerifyResult)
async def verify_ledger_snapshot(
    snapshot_date: date,
    auth: PlatformAdminDep,
    db: DbDep,
) -> LedgerVerifyResult:
    workspace: Workspace = auth[0]
    return await verify_snapshot(db, workspace.id, snapshot_date)


# ── Tenant view (review ui-fixes #11, Wave 3.5 #12) ──────────────────────────


async def ledger_scope(
    db: AsyncSession, workspace: Workspace, user: User
) -> tuple[str, dict[uuid.UUID, str]]:
    """Workspaces whose ledger ``user`` may read, within the current workspace's org.

    Returns ``(scope, {workspace_id: name})``. Platform admins and the org roles in
    ``LEDGER_ORG_ROLES`` get every workspace in the org ("tenant"); otherwise the
    workspaces where the user is an active workspace admin ("workspaces"). 403 if none.
    """
    tenant_id = workspace.tenant_id
    all_ws = {
        row.id: row.name
        for row in (
            await db.execute(
                select(Workspace.id, Workspace.name).where(Workspace.tenant_id == tenant_id)
            )
        ).all()
    }
    if user.is_platform_admin:
        return "tenant", all_ws
    org_role = (
        await db.execute(
            select(TenantUser.role).where(
                TenantUser.user_id == user.id,
                TenantUser.tenant_id == tenant_id,
                TenantUser.status == MemberStatusEnum.active,
            )
        )
    ).scalar_one_or_none()
    if org_role in LEDGER_ORG_ROLES:
        return "tenant", all_ws
    admin_of = set(
        (
            await db.execute(
                select(WorkspaceUser.workspace_id).where(
                    WorkspaceUser.user_id == user.id,
                    WorkspaceUser.workspace_id.in_(list(all_ws)),
                    WorkspaceUser.status == MemberStatusEnum.active,
                    WorkspaceUser.role == WorkspaceRoleEnum.workspace_admin,
                )
            )
        ).scalars()
    )
    if not admin_of:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Ledger access requires an admin, billing or auditor role"
        )
    return "workspaces", {wid: name for wid, name in all_ws.items() if wid in admin_of}


@router.get("/tenant/snapshots", response_model=TenantLedgerSnapshotList)
async def list_tenant_snapshots(
    auth: UserDep,
    db: DbDep,
    page: PageDep,
    response: Response,
    workspace_id: uuid.UUID | None = Query(None, description="One workspace in your scope"),
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    anchored: bool | None = Query(None, description="true: anchored off-box; false: not yet"),
) -> TenantLedgerSnapshotList:
    """Sealed daily snapshots for every workspace in the caller's ledger scope, newest
    first. 403 for a ``workspace_id`` outside the scope."""
    workspace, user = auth
    _scope, visible = await ledger_scope(db, workspace, user)
    if workspace_id is not None and workspace_id not in visible:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Workspace is outside your ledger scope")
    ids = [workspace_id] if workspace_id else list(visible)
    stmt = select(LedgerSnapshot).where(LedgerSnapshot.workspace_id.in_(ids))
    if from_date:
        stmt = stmt.where(LedgerSnapshot.snapshot_date >= from_date)
    if to_date:
        stmt = stmt.where(LedgerSnapshot.snapshot_date <= to_date)
    if anchored is True:
        stmt = stmt.where(LedgerSnapshot.anchored_at.is_not(None))
    elif anchored is False:
        stmt = stmt.where(LedgerSnapshot.anchored_at.is_(None))
    snaps = await paginate(
        db,
        stmt.order_by(
            LedgerSnapshot.snapshot_date.desc(), LedgerSnapshot.workspace_id, LedgerSnapshot.id
        ),
        page,
        response,
    )
    items = [
        TenantLedgerSnapshot(
            **_snap_to_response(s).model_dump(), workspace_name=visible.get(s.workspace_id)
        )
        for s in snaps
    ]
    return TenantLedgerSnapshotList(
        items=items, total=int(response.headers.get("X-Total-Count", len(items)))
    )


@router.get("/tenant/anchor-status", response_model=LedgerAnchorStatus)
async def tenant_anchor_status(auth: UserDep, db: DbDep) -> LedgerAnchorStatus:
    """Seal and off-box anchor coverage per workspace in the caller's scope, so an org
    admin can see at a glance which workspaces have unanchored days or no backup target."""
    workspace, user = auth
    scope, visible = await ledger_scope(db, workspace, user)
    ids = list(visible)
    agg = {
        row.workspace_id: row
        for row in (
            await db.execute(
                select(
                    LedgerSnapshot.workspace_id,
                    func.count(LedgerSnapshot.id).label("total"),
                    func.count(LedgerSnapshot.sealed_at).label("sealed"),
                    func.count(LedgerSnapshot.anchored_at).label("anchored"),
                    func.sum(
                        case(
                            (
                                LedgerSnapshot.sealed_at.is_not(None)
                                & LedgerSnapshot.anchored_at.is_(None),
                                1,
                            ),
                            else_=0,
                        )
                    ).label("unanchored"),
                    func.sum(case((LedgerSnapshot.anchor_locked.is_(True), 1), else_=0)).label(
                        "locked"
                    ),
                    func.max(LedgerSnapshot.snapshot_date).label("latest_date"),
                    func.max(LedgerSnapshot.anchored_at).label("latest_anchor"),
                )
                .where(LedgerSnapshot.workspace_id.in_(ids))
                .group_by(LedgerSnapshot.workspace_id)
            )
        ).all()
    }
    targets = set(
        (
            await db.execute(
                select(BackupTargetConfig.workspace_id).where(
                    BackupTargetConfig.workspace_id.in_(ids),
                    func.coalesce(func.trim(BackupTargetConfig.bucket), "") != "",
                )
            )
        ).scalars()
    )
    rows = []
    for wid in sorted(ids, key=lambda w: (visible[w] or "", str(w))):
        a = agg.get(wid)
        rows.append(
            LedgerWorkspaceAnchorStatus(
                workspace_id=str(wid),
                workspace_name=visible[wid],
                snapshot_count=int(a.total) if a else 0,
                sealed_count=int(a.sealed) if a else 0,
                anchored_count=int(a.anchored) if a else 0,
                unanchored_count=int(a.unanchored or 0) if a else 0,
                locked_count=int(a.locked or 0) if a else 0,
                latest_snapshot_date=a.latest_date if a else None,
                latest_anchored_at=a.latest_anchor if a else None,
                backup_target_configured=wid in targets,
            )
        )
    return LedgerAnchorStatus(scope=scope, workspaces=rows)


@router.get("/tenant/verify/{workspace_id}/{snapshot_date}", response_model=LedgerVerifyResult)
async def verify_tenant_snapshot(
    workspace_id: uuid.UUID,
    snapshot_date: date,
    auth: UserDep,
    db: DbDep,
) -> LedgerVerifyResult:
    """Re-verify one workspace's sealed day (HMAC, chain, row digests, off-box anchor),
    for any workspace in the caller's ledger scope. Read-only."""
    workspace, user = auth
    _scope, visible = await ledger_scope(db, workspace, user)
    if workspace_id not in visible:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Workspace is outside your ledger scope")
    return await verify_snapshot(db, workspace_id, snapshot_date)
