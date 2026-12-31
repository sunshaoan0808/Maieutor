"""App-wide AI budget settings, usage and over-budget consent."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import ai_budget_service

router = APIRouter()


class BudgetUpdate(BaseModel):
    monthly_token_limit: int | None = Field(default=None, ge=10_000, le=1_000_000_000)
    enabled: bool | None = None


@router.get("")
async def read_budget(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await ai_budget_service.get_budget_state(db, current_user.id)


@router.put("")
async def save_budget(
    body: BudgetUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await ai_budget_service.update_budget(
        db,
        current_user.id,
        monthly_token_limit=body.monthly_token_limit,
        enabled=body.enabled,
    )


@router.post("/consent")
async def consent(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """User explicitly agrees to continue after this month's budget is spent."""
    return await ai_budget_service.consent_to_overage(db, current_user.id)


@router.delete("/consent")
async def revoke(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await ai_budget_service.revoke_overage_consent(db, current_user.id)
