"""Schemas for the in-app notification centre (W2-D)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class NotificationItem(BaseModel):
    id: str = Field(description='"<kind>:<source uuid>", e.g. "approval:9b1d…".')
    kind: Literal["alert", "approval", "guardrail", "budget"]
    source_id: uuid.UUID
    title: str
    body: str
    severity: Literal["critical", "warning", "resolved", "action"]
    href: str
    created_at: datetime
    read: bool
    read_at: datetime | None = None


class NotificationList(BaseModel):
    items: list[NotificationItem]
    total: int
    unread: int
    sources: list[str] = Field(description="Sources this user's role can see.")


class UnreadCount(BaseModel):
    unread: int
    sources: list[str]


class MarkReadRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    all: bool = Field(default=False, description="Mark every visible notification read.")


class MarkReadResult(BaseModel):
    marked: int
    ignored: list[str] = Field(default_factory=list)
    unread: int
