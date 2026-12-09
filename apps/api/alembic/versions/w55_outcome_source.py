"""Wave 5.5 #16: inferred outcomes.

``outcomes.source`` is ``explicit`` (sent by the SDK, MCP, ingest or the Outcomes API)
or ``inferred`` (written by the ``outcomes.infer`` task for a finished run that got no
explicit outcome). A run has at most one inferred outcome.

Revision ID: w55_outcome_source
Revises: w5b_gateway_decision_engine
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w55_outcome_source"
down_revision = "w5b_gateway_decision_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "outcomes",
        sa.Column("source", sa.Text(), nullable=False, server_default=sa.text("'explicit'")),
    )
    op.create_index(
        "uq_outcomes_inferred_run",
        "outcomes",
        ["run_id"],
        unique=True,
        postgresql_where=sa.text("source = 'inferred'"),
    )


def downgrade() -> None:
    op.drop_index("uq_outcomes_inferred_run", table_name="outcomes")
    op.drop_column("outcomes", "source")
