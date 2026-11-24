"""Stream W2-E: rollup columns for Trends, and refreshable dashboard sessions.

* ``usage_hourly`` gains ``savings_usd``, ``latency_ms_sum`` and ``latency_count`` so
  the Trends endpoint reads savings and mean latency from the rollup instead of raw
  provider calls (review O-16). Existing rollup rows are backfilled from provider_calls
  at the same grain (workspace, model, provider, feature tag, end user, hour).
* ``api_keys`` gains ``refresh_hash``, ``refresh_expires_at`` and ``session_parent_id``
  (review P-06). A dashboard login now mints a short-lived access key plus a refresh
  token (HMAC-hashed here, held only in the dashboard's encrypted cookie); each refresh
  mints a new short-lived child key under the same session. Deleting the session row
  deletes its children.

Revision ID: w2e_rollups_session_refresh
Revises: security_secrets_audit_rls
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "w2e_rollups_session_refresh"
down_revision = "security_secrets_audit_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "usage_hourly",
        sa.Column("savings_usd", sa.Numeric(18, 8), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "usage_hourly",
        sa.Column("latency_ms_sum", sa.BigInteger, nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "usage_hourly",
        sa.Column("latency_count", sa.Integer, nullable=False, server_default=sa.text("0")),
    )
    op.execute(
        """
        UPDATE usage_hourly uh
        SET savings_usd = agg.savings_usd,
            latency_ms_sum = agg.latency_ms_sum,
            latency_count = agg.latency_count
        FROM (
            SELECT pc.workspace_id, pc.model, pc.provider, ar.feature_tag, pc.end_user_id,
                   date_trunc('hour', pc.created_at) AS hour,
                   COALESCE(SUM(pc.savings_usd), 0) AS savings_usd,
                   COALESCE(SUM(pc.latency_ms), 0) AS latency_ms_sum,
                   COUNT(pc.latency_ms) AS latency_count
            FROM provider_calls pc
            LEFT JOIN agent_runs ar ON ar.id = pc.run_id
            WHERE pc.status = 'success'
            GROUP BY pc.workspace_id, pc.model, pc.provider, ar.feature_tag,
                     pc.end_user_id, date_trunc('hour', pc.created_at)
        ) agg
        WHERE uh.workspace_id = agg.workspace_id
          AND uh.model = agg.model
          AND uh.provider = agg.provider
          AND uh.feature_tag IS NOT DISTINCT FROM agg.feature_tag
          AND uh.end_user_id IS NOT DISTINCT FROM agg.end_user_id
          AND uh.hour = agg.hour
        """
    )

    op.add_column("api_keys", sa.Column("refresh_hash", sa.String(64), nullable=True))
    op.add_column(
        "api_keys", sa.Column("refresh_expires_at", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column(
        "api_keys",
        sa.Column(
            "session_parent_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("api_keys.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index(
        "uq_api_keys_refresh_hash",
        "api_keys",
        ["refresh_hash"],
        unique=True,
        postgresql_where=sa.text("refresh_hash IS NOT NULL"),
    )
    op.create_index("ix_api_keys_session_parent_id", "api_keys", ["session_parent_id"])


def downgrade() -> None:
    # Child access keys only exist under a refreshable session: drop them, then the
    # columns. Remaining session keys keep working until their own expires_at.
    op.execute("DELETE FROM api_keys WHERE session_parent_id IS NOT NULL")
    op.drop_index("ix_api_keys_session_parent_id", table_name="api_keys")
    op.drop_index("uq_api_keys_refresh_hash", table_name="api_keys")
    op.drop_column("api_keys", "session_parent_id")
    op.drop_column("api_keys", "refresh_expires_at")
    op.drop_column("api_keys", "refresh_hash")
    op.drop_column("usage_hourly", "latency_count")
    op.drop_column("usage_hourly", "latency_ms_sum")
    op.drop_column("usage_hourly", "savings_usd")
