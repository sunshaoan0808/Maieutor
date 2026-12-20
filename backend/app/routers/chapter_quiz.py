"""Active chapter practice endpoints. Formal review remains /api/review."""
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import chapter_challenge_service as challenge_service
from app.services import chapter_draw_service as draw_service
from app.services import chapter_quiz_service as service

router = APIRouter(prefix="/api/quiz", tags=["chapter-quiz"])


def response(value):
    if value["status"] in ("generation_failed", "grading_failed"):
        return JSONResponse(status_code=503, content=value)
    return value


def async_response(value):
    """Start endpoints persist a generating row before the model runs."""
    if value["status"] in ("generation_failed", "grading_failed"):
        return JSONResponse(status_code=503, content=value)
    if value["status"] == "generating":
        return JSONResponse(status_code=202, content=value)
    return value


class QuizStart(BaseModel):
    attempt_id: UUID
    study_session_id: int | None = None


class QuizAnswers(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict, max_length=3)


class QuizMistakes(BaseModel):
    indexes: list[int] = Field(min_length=1, max_length=3)


class ChallengeStart(BaseModel):
    attempt_id: UUID
    study_session_id: int | None = None


Confidence = Literal["certain", "unsure", "guess"]


class ChallengeAnswer(BaseModel):
    index: int
    answer: str | None = None
    unknown: bool = False
    confidence: Confidence | None = None


class ChallengeWrongSave(BaseModel):
    index: int


class ChallengeReflection(BaseModel):
    index: int
    text: str = Field(min_length=1, max_length=500)


class DrawStart(ChallengeStart):
    mode: Literal["cards", "questions", "mixed"]


class DrawAnswer(ChallengeAnswer):
    known: bool | None = None


@router.post("/chapters/{chapter_id}/challenge")
async def start_challenge(chapter_id: int, body: ChallengeStart, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return async_response(await challenge_service.start_challenge(
        db, int(user.id), chapter_id, str(body.attempt_id), body.study_session_id))


@router.get("/challenges/{challenge_id}")
async def get_challenge(challenge_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await challenge_service.get_challenge(db, int(user.id), challenge_id)


@router.post("/challenges/{challenge_id}/answer")
async def answer_challenge(challenge_id: int, body: ChallengeAnswer, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await challenge_service.answer_challenge(
        db, int(user.id), challenge_id, body.index, body.answer,
        unknown=body.unknown, confidence=body.confidence,
    )


@router.post("/challenges/{challenge_id}/wrong-question")
async def save_challenge_wrong(challenge_id: int, body: ChallengeWrongSave, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await challenge_service.save_challenge_wrong(db, int(user.id), challenge_id, body.index)


@router.post("/challenges/{challenge_id}/reflection")
async def save_challenge_reflection(challenge_id: int, body: ChallengeReflection, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await challenge_service.save_challenge_reflection(
        db, int(user.id), challenge_id, body.index, body.text
    )


@router.post("/chapters/{chapter_id}/draw")
async def start_draw(chapter_id: int, body: DrawStart, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return response(await draw_service.start_draw(
        db, int(user.id), chapter_id, str(body.attempt_id), body.mode, body.study_session_id))


@router.get("/draw/{draw_id}")
async def get_draw(draw_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await draw_service.get_draw(db, int(user.id), draw_id)


@router.post("/draw/{draw_id}/answer")
async def answer_draw(draw_id: int, body: DrawAnswer, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await draw_service.answer_draw(
        db, int(user.id), draw_id, body.index, body.answer,
        unknown=body.unknown, known=body.known, confidence=body.confidence,
    )


@router.post("/draw/{draw_id}/wrong-question")
async def save_draw_wrong(draw_id: int, body: ChallengeWrongSave, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await draw_service.save_draw_wrong(db, int(user.id), draw_id, body.index)


@router.post("/draw/{draw_id}/reflection")
async def save_draw_reflection(draw_id: int, body: ChallengeReflection, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await draw_service.save_draw_reflection(
        db, int(user.id), draw_id, body.index, body.text
    )


@router.post("/chapters/{chapter_id}/start")
async def start(chapter_id: int, body: QuizStart, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return async_response(await service.start_quiz(db, int(user.id), chapter_id, str(body.attempt_id), body.study_session_id))


@router.get("/attempts/{attempt_id}")
async def get(attempt_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    value = await service.serialize(db, int(user.id), await service.owned_attempt(db, int(user.id), attempt_id))
    if value.get("error_code") == "generation_ambiguous":
        return JSONResponse(status_code=503, content=value)
    return value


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
    rows = (await db.scalars(select(ChapterQuizAttempt).where(
        ChapterQuizAttempt.user_id == uid, ChapterQuizAttempt.chapter_id == chapter_id,
    ).order_by(ChapterQuizAttempt.id.desc()).limit(50))).all()
    row = next((
        item for item in rows
        if (item.source_json or {}).get("mode") not in ("challenge", "draw")
    ), None)
    return {"attempt": await service.serialize(db, uid, row) if row else None}
