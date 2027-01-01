"""One definition of an active, due review, shared by badge, dashboard and coach."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.anki import AnkiCard
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.utils.utc import utc_now_db


def due_cards_where(user_id: int, now: datetime):
    return (
        AnkiCard.user_id == user_id,
        AnkiCard.retracted_at.is_(None),
        AnkiCard.due_at <= now,
        or_(AnkiCard.chapter_id.is_(None), select(Chapter.id)
            .join(Material, Material.id == Chapter.material_id)
            .where(Chapter.id == AnkiCard.chapter_id, Material.user_id == user_id)
            .correlate(AnkiCard).exists()),
    )


def due_reviews_where(user_id: int, now: datetime):
    # The unique (user_id, item_type, item_id) schedule owns the due date.
    # Check targets without multiplying rows or correlating callers' other joins.
    chapter = (
        select(Chapter.id)
        .join(Material, Material.id == Chapter.material_id)
        .where(Chapter.id == ReviewSchedule.item_id, Material.user_id == user_id)
        .correlate(ReviewSchedule).exists()
    )
    wrong = (
        select(WrongQuestion.id)
        .join(Question, Question.id == WrongQuestion.question_id)
        .join(Chapter, Chapter.id == Question.chapter_id)
        .join(Material, Material.id == Chapter.material_id)
        .where(
            WrongQuestion.id == ReviewSchedule.item_id,
            WrongQuestion.user_id == user_id,
            WrongQuestion.retracted_at.is_(None),
            Question.user_id == user_id,
            Material.user_id == user_id,
        )
        .correlate(ReviewSchedule).exists()
    )
    return (
        ReviewSchedule.user_id == int(user_id),
        ReviewSchedule.is_archived.is_(False),
        ReviewSchedule.status == "pending",
        ReviewSchedule.scheduled_date <= now,
        or_(
            and_(ReviewSchedule.item_type == "chapter", chapter),
            and_(ReviewSchedule.item_type == "question", wrong),
        ),
    )


async def count_due_reviews(
    db: AsyncSession, user_id: int, now: datetime | None = None,
) -> int:
    return int((await db.scalar(
        select(func.count(ReviewSchedule.id)).where(
            *due_reviews_where(user_id, now or utc_now_db())
        )
    )) or 0)
