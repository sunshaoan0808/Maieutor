"""Atomic display claims for a real task-completion transition."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import exists, literal, or_, select

from app.models.daily_feedback import DayCompletionAck
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.services.day_progress import get_day_progress
from app.services.user_today import user_today
from app.utils.dialect import conflict_insert
from app.utils.utc import utc_now_db


async def claim_day_completion(db, user_id: int, *, expected_day: date | None = None,
                               now: datetime | None = None) -> dict:
    moment = now or utc_now_db()
    day = await user_today(db, user_id, now=moment)
    if expected_day is not None and day != expected_day:
        return {"claimed": False, "day": day.isoformat(), "progress": None}
    planned = select(Task.id).join(Goal).where(Goal.user_id == user_id, Task.planned_date == day)
    fact = select(LearningEvent.id).where(
        LearningEvent.user_id == user_id, LearningEvent.event_type == "day.tasks_all_completed",
        LearningEvent.dedupe_key == f"day.tasks_all_completed:{day.isoformat()}",
    )
    # Check current task state and business fact in the INSERT statement itself.
    # The unique key arbitrates concurrent processes/devices; no local cache is authoritative.
    statement = conflict_insert(db, DayCompletionAck).from_select(
        ["user_id", "local_day", "claimed_at"],
        select(literal(user_id), literal(day), literal(moment)).where(
            exists(planned), ~exists(planned.where(or_(Task.status.is_(None), Task.status != "completed"))), exists(fact),
        ),
    ).on_conflict_do_nothing(index_elements=["user_id", "local_day"])
    claimed = bool((await db.execute(statement)).rowcount)
    return {
        "claimed": claimed, "day": day.isoformat(),
        "progress": await get_day_progress(db, user_id, now=moment) if claimed else None,
    }
