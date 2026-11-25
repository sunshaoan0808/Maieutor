"""One definition of an active, due review, shared by badge, dashboard and coach."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.question import ReviewSchedule
from app.utils.utc import utc_now_db


def due_reviews_where(user_id: int, now: datetime):
    return (
        ReviewSchedule.user_id == int(user_id),
        ReviewSchedule.is_archived.is_(False),
        ReviewSchedule.status == "pending",
        ReviewSchedule.scheduled_date <= now,
    )


async def count_due_reviews(
    db: AsyncSession, user_id: int, now: datetime | None = None,
) -> int:
    return int((await db.scalar(
        select(func.count(ReviewSchedule.id)).where(
            *due_reviews_where(user_id, now or utc_now_db())
        )
    )) or 0)
