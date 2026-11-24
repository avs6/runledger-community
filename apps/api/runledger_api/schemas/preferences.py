"""Schemas for the user-preferences API and global search (review W2-C)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PreferenceKind = Literal["saved_view", "pinned_filter", "recent_item", "setting"]
Density = Literal["comfortable", "compact"]
TimeFormat = Literal["relative", "absolute"]


class PreferenceCreate(BaseModel):
    """Create a preference. Saved views, pins and recent items upsert on (scope, name)."""

    kind: PreferenceKind
    scope: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=255)
    value: dict[str, Any] = Field(default_factory=dict)
    position: int = Field(0, ge=0, le=10_000)


class PreferenceUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    value: dict[str, Any] | None = None
    position: int | None = Field(None, ge=0, le=10_000)


class PreferenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    scope: str
    name: str
    value: dict[str, Any]
    position: int
    created_at: datetime
    updated_at: datetime


class PreferenceList(BaseModel):
    items: list[PreferenceResponse]
    total: int


class PreferenceSettings(BaseModel):
    """The caller's UI settings, with defaults filled in for keys never set."""

    density: Density = "comfortable"
    time_format: TimeFormat = "relative"


class PreferenceSettingsUpdate(BaseModel):
    density: Density | None = None
    time_format: TimeFormat | None = None


# ── Global search ────────────────────────────────────────────────────────────

SearchType = Literal["run", "workflow", "api_key", "route"]


class SearchHit(BaseModel):
    type: SearchType
    id: str
    title: str
    subtitle: str | None = None
    href: str
    updated_at: datetime | None = None


class SearchResponse(BaseModel):
    query: str
    items: list[SearchHit]
    total: int
    counts: dict[str, int]
    # Types the caller asked for but may not see (e.g. api_key for non-admins).
    skipped_types: list[str] = Field(default_factory=list)
