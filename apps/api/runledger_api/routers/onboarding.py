"""First-run checklist (W2-D).

Prefix: /onboarding
Auth: Bearer API key or dashboard session (workspace-scoped, read-only)

GET /onboarding/checklist   Four first-run steps, each computed from real records

Steps can't be ticked by hand, so there is no write endpoint: a step is done when the
route, gateway request, budget or policy it describes exists. See
``services/onboarding.py``. The broader readiness model stays at
``GET /settings/onboarding-status``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from runledger_api.core.db import get_db
from runledger_api.core.deps import get_current_workspace
from runledger_api.core.ratelimit import analytics_rate_limit
from runledger_api.models.tenant import Workspace
from runledger_api.schemas.onboarding import OnboardingChecklistResponse
from runledger_api.services.onboarding import compute_checklist

router = APIRouter(
    prefix="/onboarding",
    tags=["onboarding"],
    dependencies=[Depends(analytics_rate_limit)],
)


@router.get("/checklist", response_model=OnboardingChecklistResponse)
async def get_checklist(
    workspace: Annotated[Workspace, Depends(get_current_workspace)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OnboardingChecklistResponse:
    return OnboardingChecklistResponse.model_validate(await compute_checklist(db, workspace.id))
