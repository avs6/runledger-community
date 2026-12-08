"""W5-D: idempotency keys for the gateway's async write path.

gateway-rs queues finalize and mirror writes on a Redis stream; a Python worker records
them. ``gateway_write_events`` holds one row per recorded write (its ``event_id``),
inserted in the same transaction as the run, request row and budget spend, so a
redelivered entry is never counted twice. ``source`` (stream | sync | sync_fallback)
lets the System Status page show how often the gateway fell back to synchronous calls.

Revision ID: w5d_gateway_write_events
Revises: w4a_headroom_savings
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "w5d_gateway_write_events"
down_revision = "w4a_headroom_savings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "gateway_write_events",
        sa.Column("event_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("workspace_id", UUID(as_uuid=True), nullable=True),
        sa.Column("request_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_gateway_write_events_created", "gateway_write_events", ["created_at"])
    op.create_index(
        "ix_gateway_write_events_source", "gateway_write_events", ["source", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_gateway_write_events_source", table_name="gateway_write_events")
    op.drop_index("ix_gateway_write_events_created", table_name="gateway_write_events")
    op.drop_table("gateway_write_events")
