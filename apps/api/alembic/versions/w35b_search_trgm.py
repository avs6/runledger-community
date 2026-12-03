"""W3.5-B: trigram indexes for search (review W2-C carry-over, Wave 3.5 item 19).

``GET /search``, the Runs list ``q`` filter and the API key list search use
``ILIKE '%text%'`` (and ``ILIKE 'prefix%'`` on run ids). A B-tree can't serve a
leading wildcard, so on a large ``agent_runs`` table every search was a sequential
scan. ``pg_trgm`` GIN indexes let Postgres answer both forms from an index (a
BitmapOr across the matched columns).

The run-id index is on ``CAST(id AS VARCHAR)``: the expression must match what the
queries compile to (SQLAlchemy ``cast(col, String)``), or the planner won't use it.

Indexes are built ``CONCURRENTLY`` (outside the migration transaction) so upgrading a
live install doesn't block writes to ``agent_runs``. The downgrade drops the indexes
but leaves the ``pg_trgm`` extension in place: it is harmless, and other objects may
depend on it.

Revision ID: w35b_search_trgm
Revises: w35a_platform_governance
"""

from __future__ import annotations

from alembic import op

revision = "w35b_search_trgm"
down_revision = "w35a_platform_governance"
branch_labels = None
depends_on = None

# (index name, table, indexed expression)
INDEXES: list[tuple[str, str, str]] = [
    ("ix_agent_runs_id_trgm", "agent_runs", "(CAST(id AS VARCHAR))"),
    ("ix_agent_runs_feature_tag_trgm", "agent_runs", "feature_tag"),
    ("ix_agent_runs_session_id_trgm", "agent_runs", "session_id"),
    ("ix_agent_runs_end_user_id_trgm", "agent_runs", "end_user_id"),
    ("ix_workflow_definitions_name_trgm", "workflow_definitions", "name"),
    ("ix_workflow_definitions_feature_tag_trgm", "workflow_definitions", "feature_tag"),
    ("ix_workflow_definitions_gateway_alias_trgm", "workflow_definitions", "gateway_alias"),
    ("ix_api_keys_name_trgm", "api_keys", "name"),
    ("ix_api_keys_key_prefix_trgm", "api_keys", "key_prefix"),
    ("ix_gateway_routes_alias_trgm", "gateway_routes", "alias"),
    ("ix_gateway_routes_target_model_trgm", "gateway_routes", "target_model"),
    ("ix_gateway_routes_provider_trgm", "gateway_routes", "provider"),
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    with op.get_context().autocommit_block():
        for name, table, expr in INDEXES:
            # An interrupted concurrent build leaves an INVALID index behind; rebuild it on retry.
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY {name} ON {table} USING gin ({expr} gin_trgm_ops)"
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _table, _expr in reversed(INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
