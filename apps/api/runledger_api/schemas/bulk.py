"""Shared shapes for bulk endpoints (review W2-C, Wave 3.5 #18).

Every bulk endpoint takes up to 100 ids and one action, applies it to each id on its
own, and reports per item: ``updated`` (ids now in the target state, including ones that
already were) and ``failed`` (id + reason). A bad id never fails the whole request.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

BULK_MAX = 100


class BulkFailure(BaseModel):
    id: uuid.UUID
    detail: str


class BulkResult(BaseModel):
    action: str
    updated: list[uuid.UUID]
    failed: list[BulkFailure]


class ApiKeyBulkAction(BaseModel):
    """Revoke several API keys. Revocation is permanent, so the UI confirms first."""

    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=BULK_MAX)
    action: str = Field("revoke", pattern="^revoke$")


class AlertRuleBulkAction(BaseModel):
    """Enable, disable (both reversible: the UI offers undo) or delete alert rules."""

    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=BULK_MAX)
    action: str = Field(..., pattern="^(enable|disable|delete)$")
