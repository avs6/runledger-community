"""W4-A: Headroom savings recorded on gateway_requests.

The Context Compiler's headroom stage reports what it did to each request; finalize
stores it next to the request so savings are recorded, not modelled:
``headroom_status`` (applied | skipped | failed_open), ``headroom_reason``,
``headroom_mode`` (cache | token | agent), input tokens before / after / saved, and
``headroom_cost_saved_usd`` (saved tokens at the serving route's input price).

Revision ID: w4a_headroom_savings
Revises: w35c_notification_kinds
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w4a_headroom_savings"
down_revision = "w35c_notification_kinds"
branch_labels = None
depends_on = None

COLUMNS = (
    ("headroom_status", sa.String(16)),
    ("headroom_reason", sa.Text()),
    ("headroom_mode", sa.String(16)),
    ("headroom_tokens_before", sa.Integer()),
    ("headroom_tokens_after", sa.Integer()),
    ("headroom_tokens_saved", sa.Integer()),
    ("headroom_cost_saved_usd", sa.Numeric(18, 8)),
)


def upgrade() -> None:
    for name, type_ in COLUMNS:
        op.add_column("gateway_requests", sa.Column(name, type_, nullable=True))
    op.create_check_constraint(
        "ck_gateway_requests_headroom_status",
        "gateway_requests",
        "headroom_status IS NULL OR headroom_status IN ('applied', 'skipped', 'failed_open')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_gateway_requests_headroom_status", "gateway_requests", type_="check")
    for name, _ in reversed(COLUMNS):
        op.drop_column("gateway_requests", name)
