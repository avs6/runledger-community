"""
The published gateway rule snapshot of each workspace (W5-A).

One row per workspace: the monotonic ``version`` and the content hash of the snapshot
last published to Redis. The body itself lives in Redis (``services/gateway_snapshot``);
this row is what keeps the version monotonic when Redis is flushed or restarted, and
what the System Status page and the operator endpoint read.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from runledger_api.core.db import Base


class GatewayRuleSnapshot(Base):
    __tablename__ = "gateway_rule_snapshots"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True),
        sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Bumped by one each time the content changes; never goes back.
    version: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    # sha256 of the canonical body bytes.
    content_hash: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    # How many "requires_python" markers the snapshot carries (Rust falls back for them).
    fallback_markers: Mapped[int] = mapped_column(
        sa.Integer, nullable=False, server_default=sa.text("0")
    )
    # When this version's content was first built.
    built_at: Mapped[datetime] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=False)
    # When it was last written to Redis (a rebuild with unchanged content refreshes it).
    published_at: Mapped[datetime] = mapped_column(sa.TIMESTAMP(timezone=True), nullable=False)
    # What triggered the last publish: an audit action, "startup", "rebuild", "reconcile".
    trigger: Mapped[str | None] = mapped_column(sa.String(64), nullable=True)
    # Milliseconds from the audited commit to the Redis write (audit-triggered publishes).
    publish_latency_ms: Mapped[float | None] = mapped_column(sa.Float, nullable=True)
