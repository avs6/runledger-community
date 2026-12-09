"""W5-B: per-workspace gateway decision engine (python | shadow | rust).

gateway-rs can decide a request from the rule snapshot instead of calling the Python
preflight. ``workspaces.gateway_decision_engine`` says which engine decides for the
workspace: ``python`` (the preflight, default), ``shadow`` (the preflight decides, the
Rust engine decides too and the two answers are compared) or ``rust`` (the Rust engine
decides; anything it can't decide still takes the preflight). It is part of the rule
snapshot, so switching back is one audited change, no redeploy.

Revision ID: w5b_gateway_decision_engine
Revises: w5d_gateway_write_events
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w5b_gateway_decision_engine"
down_revision = "w5d_gateway_write_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "gateway_decision_engine",
            sa.String(16),
            nullable=False,
            server_default="python",
        ),
    )
    op.create_check_constraint(
        "ck_workspaces_gateway_decision_engine",
        "workspaces",
        "gateway_decision_engine IN ('python', 'shadow', 'rust')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_workspaces_gateway_decision_engine", "workspaces", type_="check")
    op.drop_column("workspaces", "gateway_decision_engine")
