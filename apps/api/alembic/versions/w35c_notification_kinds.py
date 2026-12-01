"""W3.5-C: guardrail alerts and budget breaches in the notification centre.

The feed now also covers ``guardrail_alerts`` and ``budget_breaches``, so read state
can be stored for the ``guardrail`` and ``budget`` kinds. Only the check constraint
on ``notification_reads.kind`` changes.

Revision ID: w35c_notification_kinds
Revises: w2d_notification_reads
"""

from __future__ import annotations

from alembic import op

revision = "w35c_notification_kinds"
down_revision = "w2d_notification_reads"
branch_labels = None
depends_on = None

CONSTRAINT = "ck_notification_reads_kind"


def upgrade() -> None:
    op.drop_constraint(CONSTRAINT, "notification_reads", type_="check")
    op.create_check_constraint(
        CONSTRAINT,
        "notification_reads",
        "kind IN ('alert', 'approval', 'guardrail', 'budget')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM notification_reads WHERE kind IN ('guardrail', 'budget')")
    op.drop_constraint(CONSTRAINT, "notification_reads", type_="check")
    op.create_check_constraint(
        CONSTRAINT, "notification_reads", "kind IN ('alert', 'approval')"
    )
