"""Authenticated read/undo routes for automatic coach practice feedback."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.coach_answer_feedback import list_coach_practice_feedback, undo_coach_practice

router = APIRouter()


@router.get("/practice-feedback")
async def practice_feedback(
    conversation_id: int = Query(gt=0), turn_id: str | None = None,
    db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    return await list_coach_practice_feedback(db, user.id, conversation_id, turn_id)


@router.delete("/evidence/{evidence_id}")
async def undo_practice_evidence(
    evidence_id: int, db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await undo_coach_practice(db, user.id, evidence_id=evidence_id)
    await db.commit()
    return result


@router.delete("/practice-events/{event_id}")
async def undo_practice_event(
    event_id: int, db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await undo_coach_practice(db, user.id, event_id=event_id)
    await db.commit()
    return result
