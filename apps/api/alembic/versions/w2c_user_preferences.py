"""Power-user features (review W2-C): one per-user preferences table.

``user_preferences`` holds saved views, pinned filters, recent items and UI settings
(density, time format) for a (workspace, user). W1-E's ``saved_views`` rows are copied in
as ``kind='saved_view'`` with the same ids, then ``saved_views`` is dropped. Downgrade
copies saved views back and drops the new table (pins, recents and settings are lost,
which is fine: they are UI conveniences).

The table gets the same row-level-security policy as the other tenant tables
(security_secrets_audit_rls).

Revision ID: w2c_user_preferences
Revises: security_secrets_audit_rls
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "w2c_user_preferences"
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


def _owner_columns() -> list[sa.Column]:
    return [
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            PGUUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    ]


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        *_owner_columns(),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("value", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        *_timestamps(),
        sa.UniqueConstraint(
            "workspace_id", "user_id", "kind", "scope", "name", name="uq_user_preferences_key"
        ),
        sa.CheckConstraint(
            "kind IN ('saved_view', 'pinned_filter', 'recent_item', 'setting')",
            name="ck_user_preferences_kind",
        ),
    )
    op.create_index(
        "ix_user_preferences_owner",
        "user_preferences",
        ["workspace_id", "user_id", "kind", "updated_at"],
    )
    op.execute(
        """
        INSERT INTO user_preferences (id, workspace_id, user_id, kind, scope, name, value,
                                      position, created_at, updated_at)
        SELECT id, workspace_id, user_id, 'saved_view', page, name,
               jsonb_build_object('query', query), 0, created_at, updated_at
        FROM saved_views
        """
    )
    op.drop_index("ix_saved_views_owner", table_name="saved_views")
    op.drop_table("saved_views")

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE user_preferences ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE user_preferences FORCE ROW LEVEL SECURITY")
        op.execute(
            "CREATE POLICY rl_tenant_isolation ON user_preferences "
            f"USING ({RLS_POLICY}) WITH CHECK ({RLS_POLICY})"
        )


def downgrade() -> None:
    op.create_table(
        "saved_views",
        *_owner_columns(),
        sa.Column("page", sa.String(32), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("query", sa.Text(), nullable=False, server_default=""),
        *_timestamps(),
        sa.UniqueConstraint("workspace_id", "user_id", "page", "name", name="uq_saved_views_name"),
    )
    op.create_index("ix_saved_views_owner", "saved_views", ["workspace_id", "user_id", "page"])
    # Only views on the three pages W1-E supported fit the old table.
    op.execute(
        """
        INSERT INTO saved_views (id, workspace_id, user_id, page, name, query,
                                 created_at, updated_at)
        SELECT id, workspace_id, user_id, scope, left(name, 120),
               coalesce(value->>'query', ''), created_at, updated_at
        FROM user_preferences
        WHERE kind = 'saved_view' AND scope IN ('runs', 'explorer', 'sessions')
        ON CONFLICT DO NOTHING
        """
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY IF EXISTS rl_tenant_isolation ON user_preferences")
    op.drop_index("ix_user_preferences_owner", table_name="user_preferences")
    op.drop_table("user_preferences")
