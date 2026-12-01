"""Per-user read state for the in-app notification centre (W2-D).

Notifications themselves are not stored: the feed is built on request from the
records that already exist (``alert_firings``, pending ``approvals``,
``guardrail_alerts`` and ``budget_breaches``). This table
only remembers which of those a user has marked read, keyed on the source record.
"""

from __future__ import annotations

import uuid
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from runledger_api.core.db import Base

NOTIFICATION_KINDS = ("alert", "approval", "guardrail", "budget")


class NotificationRead(Base):
    __tablename__ = "notification_reads"
    __table_args__ = (
        sa.UniqueConstraint("user_id", "kind", "source_id", name="uq_notification_reads_source"),
        sa.Index("ix_notification_reads_workspace_user", "workspace_id", "user_id"),
        sa.CheckConstraint(
            "kind IN ('alert', 'approval', 'guardrail', 'budget')",
            name="ck_notification_reads_kind",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(sa.String(16), nullable=False)
    source_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    read_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.text("NOW()"), nullable=False
    )
