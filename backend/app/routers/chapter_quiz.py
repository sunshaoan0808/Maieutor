"""Active chapter practice endpoints. Formal review remains /api/review."""
from uuid import UUID
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import chapter_quiz_service as service

router = APIRouter(prefix="/api/quiz", tags=["chapter-quiz"])


def response(value):
    if value["status"] in ("generation_failed", "grading_failed"):
        return JSONResponse(status_code=503, content=value)
    return value


class QuizStart(BaseModel):
    attempt_id: UUID
    study_session_id: int | None = None


class QuizAnswers(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict, max_length=3)


class QuizMistakes(BaseModel):
    indexes: list[int] = Field(min_length=1, max_length=3)


@router.post("/chapters/{chapter_id}/start")
async def start(chapter_id: int, body: QuizStart, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return response(await service.start_quiz(db, int(user.id), chapter_id, str(body.attempt_id), body.study_session_id))


@router.get("/attempts/{attempt_id}")
async def get(attempt_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.serialize(db, int(user.id), await service.owned_attempt(db, int(user.id), attempt_id))


@router.put("/attempts/{attempt_id}/answers")
async def save(attempt_id: int, body: QuizAnswers, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.save_answers(db, int(user.id), attempt_id, body.answers)


@router.post("/attempts/{attempt_id}/submit")
async def submit(attempt_id: int, body: QuizAnswers, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return response(await service.submit_quiz(db, int(user.id), attempt_id, body.answers))


@router.post("/attempts/{attempt_id}/wrong-questions")
async def wrong_questions(attempt_id: int, body: QuizMistakes, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await service.add_wrong_answers(db, int(user.id), attempt_id, body.indexes)


@router.get("/chapters/{chapter_id}/latest")
async def latest(chapter_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    from sqlalchemy import select
    from app.models.chapter_quiz import ChapterQuizAttempt
    uid = int(user.id)
    await service.owned_chapter(db, uid, chapter_id)
    row = await db.scalar(select(ChapterQuizAttempt).where(
        ChapterQuizAttempt.user_id == uid, ChapterQuizAttempt.chapter_id == chapter_id,
    ).order_by(ChapterQuizAttempt.id.desc()).limit(1))
    return {"attempt": await service.serialize(db, uid, row) if row else None}
