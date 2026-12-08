"""W5-A: gateway rule snapshot versions.

One row per workspace with the monotonic version, content hash, size and publish
time of the rule snapshot the API publishes to Redis for gateway-rs. The body lives in
Redis; this table keeps the version monotonic across Redis restarts and feeds the
operator endpoint and the System Status page.

Revision ID: w5a_rule_snapshots
Revises: w4a_headroom_savings
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "w5a_rule_snapshots"
down_revision = "w4a_headroom_savings"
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
        "gateway_rule_snapshots",
        sa.Column(
            "workspace_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("fallback_markers", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("built_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("trigger", sa.String(64), nullable=True),
        sa.Column("publish_latency_ms", sa.Float(), nullable=True),
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE gateway_rule_snapshots ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE gateway_rule_snapshots FORCE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY rl_tenant_isolation ON gateway_rule_snapshots "
            f"USING ({RLS_POLICY}) WITH CHECK ({RLS_POLICY})"
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS rl_tenant_isolation ON gateway_rule_snapshots")
    op.drop_table("gateway_rule_snapshots")
