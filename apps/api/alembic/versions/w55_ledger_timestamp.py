"""Wave 5.5 #17: RFC 3161 trusted timestamps on sealed ledger snapshots.

An external Time-Stamping Authority signs the digest of each sealed snapshot's anchor
payload; the token (DER, base64), the TSA URL, the time it attests and the signing
certificate's subject are stored with the snapshot and checked on every verify.

Revision ID: w55_ledger_timestamp
Revises: w55_outcome_source
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w55_ledger_timestamp"
down_revision = "w55_outcome_source"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ledger_snapshots", sa.Column("tsa_token", sa.Text(), nullable=True))
    op.add_column("ledger_snapshots", sa.Column("tsa_url", sa.Text(), nullable=True))
    op.add_column(
        "ledger_snapshots", sa.Column("tsa_time", sa.TIMESTAMP(timezone=True), nullable=True)
    )
    op.add_column("ledger_snapshots", sa.Column("tsa_signer", sa.Text(), nullable=True))


def downgrade() -> None:
    for column in ("tsa_signer", "tsa_time", "tsa_url", "tsa_token"):
        op.drop_column("ledger_snapshots", column)
