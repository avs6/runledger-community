"""W2-D: per-user read state for the notification centre.

The notification feed is computed from ``alert_firings`` and pending ``approvals``;
``notification_reads`` only records which of those a user has marked read. The
table gets the same row-level-security policy as the other tenant tables
(``security_secrets_audit_rls``).

Revision ID: w2d_notification_reads
Revises: security_secrets_audit_rls
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "w2d_notification_reads"
down_revision = "security_secrets_audit_rls"
branch_labels = None
depends_on = None

RLS_POLICY = """
    coalesce(current_setting('app.tenant_id', true), '') = ''
    OR (
        workspace_id IN (
            SELECT w.id FROM workspaces w
            WHERE w.tenant_id::text = current_setting('app.tenant_id', true)
        )
        AND (
            coalesce(current_setting('app.workspace_id', true), '') = ''
            OR workspace_id::text = current_setting('app.workspace_id', true)
        )
    )
"""


def upgrade() -> None:
    op.create_table(
        "notification_reads",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column(
            "user_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("source_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column(
            "read_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "kind", "source_id", name="uq_notification_reads_source"),
        sa.CheckConstraint("kind IN ('alert', 'approval')", name="ck_notification_reads_kind"),
    )
    op.create_index(
        "ix_notification_reads_workspace_user", "notification_reads", ["workspace_id", "user_id"]
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE notification_reads ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE notification_reads FORCE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY rl_tenant_isolation ON notification_reads "
            f"USING ({RLS_POLICY}) WITH CHECK ({RLS_POLICY})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS rl_tenant_isolation ON notification_reads")
    op.drop_index("ix_notification_reads_workspace_user", table_name="notification_reads")
    op.drop_table("notification_reads")
