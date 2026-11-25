"""Read-only daily progress and explicit at-most-once display acknowledgement."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.day_progress import get_day_progress
from app.services.daily_feedback import claim_day_completion
from app.services.review_reminders import snooze_review_reminder

router = APIRouter()


class CompletionClaim(BaseModel):
    day: date


@router.get("/day-progress")
async def day_progress(day: Literal["today", "yesterday"] = "today", db: AsyncSession = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    return await get_day_progress(db, int(current_user.id), day=day)


@router.post("/day-completion/claim")
async def claim(body: CompletionClaim, db: AsyncSession = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    return await claim_day_completion(db, int(current_user.id), expected_day=body.day)


@router.post("/review-reminder/snooze")
async def snooze(body: CompletionClaim, db: AsyncSession = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    return await snooze_review_reminder(db, int(current_user.id), expected_day=body.day)
