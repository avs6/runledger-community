"""Wave 5.5 #18: SCIM 2.0 provisioning.

``scim_tokens``: bearer tokens an identity provider uses on ``/scim/v2``; each provisions
into one workspace of one org, with a default workspace role and a map from SCIM group
names to workspace roles. Users and access groups created through SCIM carry their
IdP ``externalId`` and a ``scim_managed`` flag.

Revision ID: w55_scim
Revises: w55_ledger_timestamp
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "w55_scim"
down_revision = "w55_ledger_timestamp"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scim_tokens",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "workspace_id",
            UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("token_prefix", sa.String(16), nullable=False),
        sa.Column("default_role", sa.String(32), nullable=False, server_default="viewer"),
        sa.Column("group_roles", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_by", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("NOW()"),
            nullable=False,
        ),
        sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column("tenant_users", sa.Column("scim_external_id", sa.Text(), nullable=True))
    op.add_column(
        "tenant_users",
        sa.Column("scim_managed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("access_groups", sa.Column("scim_external_id", sa.Text(), nullable=True))
    op.add_column(
        "access_groups",
        sa.Column("scim_managed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("access_groups", "scim_managed")
    op.drop_column("access_groups", "scim_external_id")
    op.drop_column("tenant_users", "scim_managed")
    op.drop_column("tenant_users", "scim_external_id")
    op.drop_table("scim_tokens")
