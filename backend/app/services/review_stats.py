"""Read-only review activity from immutable canonical completion events."""
from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learning_event import LearningEvent
from app.services.behavior_evidence_service import resolve_analysis_time_zone
from app.utils.utc import to_db_utc, to_utc, utc_now_db


def review_event_conditions(user_id: int, *, start_utc: datetime, end_utc: datetime):
    """Use half-open UTC bounds so a midnight event belongs to one day only."""
    return (
        LearningEvent.user_id == user_id,
        LearningEvent.event_type == "review.completed",
        LearningEvent.timestamp >= to_db_utc(start_utc),
        LearningEvent.timestamp < to_db_utc(end_utc),
    )


async def review_activity(
    db: AsyncSession, user_id: int, *, start_utc: datetime, end_utc: datetime,
) -> dict:
    """Count attempts, distinct review keys and quality >= 3 in [start, end).

    Scheduling status and later item edits never change these historical counts.
    The canonical event writer owns submission deduplication.
    """
    payload = LearningEvent.event_data
    item_type = payload["item_type"].as_string()
    quality = payload["quality"].as_integer()
    result = (await db.execute(select(
        func.count(LearningEvent.id),
        func.count(func.distinct(payload["review_key"].as_string())),
        func.coalesce(func.sum(case((quality >= 3, 1), else_=0)), 0),
        *(func.coalesce(func.sum(case((item_type == kind, 1), else_=0)), 0)
          for kind in ("chapter", "question", "anki_card")),
    ).where(*review_event_conditions(
        user_id, start_utc=start_utc, end_utc=end_utc,
    )))).one()
    return {
        "done": int(result[0]), "items": int(result[1]), "remembered": int(result[2]),
        "by_type": dict(zip(("chapter", "question", "card"), map(int, result[3:]))),
    }


async def review_period_bounds(
    db: AsyncSession, user_id: int, *, days: int, now: datetime | None = None,
) -> dict:
    """Seven days means the current local week; other windows include today."""
    zone_name, _ = await resolve_analysis_time_zone(db, user_id)
    zone = ZoneInfo(zone_name)
    current = to_utc(now or utc_now_db())
    today = current.astimezone(zone).date()
    start = today - timedelta(days=today.weekday() if days == 7 else max(1, days) - 1)
    end = today + timedelta(days=1)
    return {
        "start_utc": to_db_utc(datetime.combine(start, time.min, tzinfo=zone)),
        "end_utc": min(to_db_utc(current) + timedelta(microseconds=1),
                       to_db_utc(datetime.combine(end, time.min, tzinfo=zone))),
        "local_start": start.isoformat(), "local_end_exclusive": end.isoformat(),
        "time_zone": zone_name, "kind": "current_week" if days == 7 else "calendar_days",
    }
