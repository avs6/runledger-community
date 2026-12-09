"""Pydantic schemas for ledger endpoints (Phase 11)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel


class LedgerSnapshotResponse(BaseModel):
    id: str
    workspace_id: str
    snapshot_date: date
    total_cost_usd: Decimal
    model_breakdown: dict[str, Any]
    call_count: int
    hash: str
    key_id: str
    prev_hash: str | None = None
    entry_count: int | None = None
    sealed_at: datetime | None = None
    anchor_uri: str | None = None
    anchored_at: datetime | None = None
    anchor_locked: bool | None = None
    # External RFC 3161 anchor (Wave 5.5 #17): when the TSA says the snapshot existed,
    # which TSA and which certificate signed it.
    tsa_time: datetime | None = None
    tsa_url: str | None = None
    tsa_signer: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class LedgerTimestampExport(BaseModel):
    """What an auditor needs to verify a snapshot's timestamp offline: the payload the
    digest covers, its SHA-256 and the RFC 3161 token (``openssl ts -verify -data``)."""

    snapshot_date: date
    payload: dict[str, Any]
    payload_json: str
    digest_sha256: str
    token_b64: str
    tsa_url: str | None
    tsa_time: datetime | None
    tsa_signer: str | None


class LedgerSnapshotList(BaseModel):
    items: list[LedgerSnapshotResponse]


class LedgerVerifyResult(BaseModel):
    snapshot_date: date
    # ok | late_data | incomplete | tampered | unsealed_drift | not_found
    status: str
    stored_hash: str | None
    computed_hash: str | None
    match: bool
    sealed: bool = False
    chain_ok: bool | None = None
    entry_count: int | None = None
    modified_rows: int = 0
    missing_rows: int = 0
    late_enriched_rows: int = 0
    late_arrival_rows: int = 0
    # Off-box anchor: True matches, False differs (tampering), None not checkable.
    anchored: bool = False
    anchor_ok: bool | None = None
    # Trusted timestamp (Wave 5.5 #17): True verifies, False doesn't (tampering), None none.
    timestamped: bool = False
    timestamp_ok: bool | None = None
    timestamp_time: datetime | None = None
    detail: str | None = None


class LedgerVerificationSummary(BaseModel):
    total_snapshots: int
    ok_count: int
    tampered_count: int
    pending_count: int
    latest_status: str | None = None


class LedgerClosedPeriodSummary(BaseModel):
    id: str
    period_start: date
    period_end: date
    total_cost_usd: Decimal | None
    net_cost_usd: Decimal | None
    closed_at: datetime | None


class LedgerChargebackSummary(BaseModel):
    period: str
    dimension: str
    total_cost_usd: Decimal
    covered_cost_usd: Decimal
    unallocated_cost_usd: Decimal
    breakdown_count: int


class LedgerBackupEvidenceSummary(BaseModel):
    id: str
    bucket: str
    manifest_key: str | None
    checksum: str | None
    integrity_status: str
    artifact_count: int
    created_at: datetime


class LedgerClosureSummary(BaseModel):
    generated_at: datetime
    readiness_status: str
    evidence_score: int
    missing_evidence: list[str]
    latest_snapshot: LedgerSnapshotResponse | None = None
    verification: LedgerVerificationSummary
    latest_closed_period: LedgerClosedPeriodSummary | None = None
    chargeback: LedgerChargebackSummary | None = None
    latest_backup_snapshot: LedgerBackupEvidenceSummary | None = None
    recent_audit_event_count: int = 0


# ── Tenant-scoped ledger (review ui-fixes #11, Wave 3.5 #12) ─────────────────


class TenantLedgerSnapshot(LedgerSnapshotResponse):
    workspace_name: str | None = None


class TenantLedgerSnapshotList(BaseModel):
    items: list[TenantLedgerSnapshot]
    total: int


class LedgerWorkspaceAnchorStatus(BaseModel):
    workspace_id: str
    workspace_name: str | None = None
    snapshot_count: int
    sealed_count: int
    anchored_count: int
    # Sealed but not yet written off-box (the daily worker retries them).
    unanchored_count: int
    locked_count: int
    latest_snapshot_date: date | None = None
    latest_anchored_at: datetime | None = None
    backup_target_configured: bool


class LedgerAnchorStatus(BaseModel):
    """Per-workspace seal and anchor coverage for the caller's ledger scope."""

    scope: str  # "tenant" (every workspace in the org) | "workspaces" (the ones you admin)
    workspaces: list[LedgerWorkspaceAnchorStatus]
