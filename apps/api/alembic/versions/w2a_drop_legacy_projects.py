"""Drop the legacy projects, project_keys and team_models tables (review fc-legacy, W2-A).

Nothing reads or writes them any more: the projects router was removed, the gateway's
Project/TeamModel budget and fallback lookups were removed in Wave 1 (A-17, G-16), and the
/projects and /team-models pages now redirect to Workspaces and the Gateway's Providers tab.
No other table references them. The downgrade recreates the empty tables.

Revision ID: w2a_drop_legacy_projects
Revises: w2e_rollups_session_refresh
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID

revision = "w2a_drop_legacy_projects"
down_revision = "w2e_rollups_session_refresh"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS team_models")
    op.execute("DROP TABLE IF EXISTS project_keys")
    op.execute("DROP TABLE IF EXISTS projects")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    ]


def downgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("owner", sa.String(128), nullable=True),
        sa.Column("budget_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("budget_period", sa.String(16), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'")),
        *_timestamps(),
    )
    op.create_index("ix_projects_workspace", "projects", ["workspace_id"])
    op.create_table(
        "project_keys",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("api_key_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
    )
    op.create_index("ix_project_keys_project", "project_keys", ["project_id"])
    op.create_index("ix_project_keys_key", "project_keys", ["api_key_id"])
    op.create_table(
        "team_models",
        sa.Column("id", PGUUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", PGUUID(as_uuid=True), nullable=False),
        sa.Column("team_name", sa.String(128), nullable=False),
        sa.Column("model_name", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("api_base_url", sa.Text, nullable=True),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("budget_usd", sa.Numeric(14, 6), nullable=True),
        sa.Column("budget_period", sa.String(16), nullable=True),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.text("true")),
        sa.Column("logging_opt_out", sa.Boolean, nullable=False, server_default=sa.text("false")),
        sa.Column(
            "health_status", sa.String(16), nullable=False, server_default=sa.text("'unknown'")
        ),
        sa.Column("last_health_check", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("total_calls", sa.Integer, nullable=False, server_default=sa.text("0")),
        sa.Column("total_cost_usd", sa.Numeric(14, 6), nullable=False, server_default=sa.text("0")),
        sa.Column("config", JSONB, nullable=False, server_default=sa.text("'{}'")),
        *_timestamps(),
    )
    op.create_index("ix_team_models_workspace", "team_models", ["workspace_id"])
