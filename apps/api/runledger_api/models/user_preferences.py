"""Per-user preferences: saved views, pinned filters, recent items and UI settings.

One table holds every kind of preference a dashboard user keeps (review W2-C). Rows are
private to (workspace, user): nothing here is shared with other members, and nothing
here changes what the API enforces. It replaces W1-E's ``saved_views`` table.

``kind`` / ``scope`` / ``name`` / ``value`` by kind:

==============  ===========================  ====================  =========================
kind            scope                        name                  value
==============  ===========================  ====================  =========================
saved_view      list page (runs, explorer…)  view name             {"query": "<url query>"}
pinned_filter   list page                    filter label          {"query": "<url query>"}
recent_item     entity type (run, workflow…) entity id             {"label", "href"}
setting         ``global``                   setting key           {"value": ...}
==============  ===========================  ====================  =========================
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from runledger_api.core.db import Base

PREFERENCE_KINDS = ("saved_view", "pinned_filter", "recent_item", "setting")

# List pages that keep saved views and pinned filters.
VIEW_PAGES = ("runs", "explorer", "sessions", "workflows", "api_keys", "routes")

# Entity types a recent item can point at (the same set GET /search returns, plus pages).
RECENT_TYPES = ("run", "workflow", "api_key", "route", "page")

# Settings and their allowed values. Unknown keys are rejected so the table cannot become
# a free-form key/value store.
SETTINGS: dict[str, tuple[str, ...]] = {
    "density": ("comfortable", "compact"),
    "time_format": ("relative", "absolute"),
}
SETTING_DEFAULTS: dict[str, str] = {"density": "comfortable", "time_format": "relative"}

# Most recent items kept per user and workspace; older ones are trimmed on write.
RECENT_LIMIT = 20


class UserPreference(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        sa.UniqueConstraint(
            "workspace_id", "user_id", "kind", "scope", "name", name="uq_user_preferences_key"
        ),
        sa.Index("ix_user_preferences_owner", "workspace_id", "user_id", "kind", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(sa.String(32), nullable=False)
    scope: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    name: Mapped[str] = mapped_column(sa.String(255), nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sa.text("'{}'::jsonb")
    )
    position: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
    )
