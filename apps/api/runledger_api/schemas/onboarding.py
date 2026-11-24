"""Schemas for the first-run checklist (W2-D)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ChecklistStepResponse(BaseModel):
    key: str
    title: str
    description: str
    done: bool
    evidence: str = Field(description="Which records made the step done, or why it is not.")
    href: str = Field(description="Dashboard page where the step is completed.")
    docs_path: str = Field(description="Path under docs/ that explains the step.")
    completed_at: datetime | None = None
    count: int = 0
    meta: dict[str, Any] = Field(default_factory=dict)


class WorkflowSummary(BaseModel):
    defined: bool
    count: int
    wizard_href: str


class OnboardingChecklistResponse(BaseModel):
    steps: list[ChecklistStepResponse]
    completed: int
    total: int
    pct: int
    workflow: WorkflowSummary
