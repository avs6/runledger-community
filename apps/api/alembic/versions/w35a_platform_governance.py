"""W3.5-A: platform and governance schema fixes.

* ``prompt_versions.variables`` was created as ``JSON`` (migration 011) while the model
  declares ``JSONB``; convert it so the database matches the model (schema drift,
  Wave 3.5 item 14).
* Plugins are webhook-only (item 11): plugins of the removed transformer / enricher /
  validator types never ran, so they are deactivated (kept for history, not deleted).

Revision ID: w35a_platform_governance
Revises: w2d_notification_reads
"""

from __future__ import annotations

from alembic import op

revision = "w35a_platform_governance"
down_revision = "w2d_notification_reads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE prompt_versions ALTER COLUMN variables DROP DEFAULT")
    op.execute(
        "ALTER TABLE prompt_versions ALTER COLUMN variables TYPE JSONB USING variables::jsonb"
    )
    op.execute("ALTER TABLE prompt_versions ALTER COLUMN variables SET DEFAULT '[]'::jsonb")
    op.execute(
        "UPDATE plugins SET is_active = false, updated_at = now() "
        "WHERE plugin_type <> 'webhook' AND is_active"
    )


def downgrade() -> None:
    # Deactivated non-webhook plugins stay deactivated: they never ran.
    op.execute("ALTER TABLE prompt_versions ALTER COLUMN variables DROP DEFAULT")
    op.execute(
        "ALTER TABLE prompt_versions ALTER COLUMN variables TYPE JSON USING variables::json"
    )
    op.execute("ALTER TABLE prompt_versions ALTER COLUMN variables SET DEFAULT '[]'::json")
