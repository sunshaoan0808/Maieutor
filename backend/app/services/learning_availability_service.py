"""Stage B learning availability and planner ownership.

Availability is execution policy, never a mastery signal and never a route-direction
write boundary. A single-day override cannot mutate the weekly/default budget.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.adaptive_schedule import LearningAvailability, LearningDayOverride
from app.models.goal import Goal
from app.models.learning_roadmap import LearningRoadmapVersion
from app.services.behavior_evidence_service import resolve_analysis_time_zone
from app.services.coach_time_service import normalize_coach_time_zone
from app.services.learning_event_service import record_learning_event
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db


DEFAULT_DAILY_MINUTES = 120
MAX_DAILY_MINUTES = 1440
PLANNING_MODES = frozenset({"legacy", "adaptive"})


class AvailabilityConflict(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _validate_minutes(value: int, *, field: str = "minutes") -> int:
    number = int(value)
    if not 0 <= number <= MAX_DAILY_MINUTES:
        raise HTTPException(status_code=422, detail=f"{field} 必须在 0–1440 分钟之间")
    return number


def canonical_weekday_minutes(value: dict[str, Any] | None) -> dict[str, int]:
    if not value:
        return {}
    result: dict[str, int] = {}
    for raw_key, raw_minutes in value.items():
        key = str(raw_key).strip()
        if key not in {str(i) for i in range(7)}:
            raise HTTPException(status_code=422, detail="weekday_minutes 仅允许键 0..6（周一到周日）")
        if raw_minutes is None:
            continue
        result[key] = _validate_minutes(int(raw_minutes), field=f"weekday_minutes[{key}]")
    return result


async def owned_goal(db: AsyncSession, user_id: int, goal_id: int) -> Goal:
    goal = await db.scalar(select(Goal).where(
        Goal.id == int(goal_id),
        Goal.user_id == int(user_id),
    ))
    if goal is None:
        raise HTTPException(status_code=404, detail="目标不存在")
    return goal


async def active_route_version(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> LearningRoadmapVersion | None:
    return await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == int(user_id),
        LearningRoadmapVersion.goal_id == int(goal_id),
        LearningRoadmapVersion.status == "active",
    ))


def availability_dict(
    row: LearningAvailability | None,
    *,
    goal_id: int,
    time_zone: str,
    seeded_auto_shift: bool = False,
) -> dict[str, Any]:
    if row is None:
        return {
            "id": None,
            "goal_id": int(goal_id),
            "time_zone": time_zone,
            "default_minutes": DEFAULT_DAILY_MINUTES,
            "weekday_minutes": {},
            "auto_shift_unlocked": bool(seeded_auto_shift),
            "planning_mode": "legacy",
            "revision": 0,
            "last_auto_shift_at": None,
            "persisted": False,
        }
    return {
        "id": int(row.id),
        "goal_id": int(row.goal_id),
        "time_zone": row.time_zone,
        "default_minutes": int(row.default_minutes),
        "weekday_minutes": {
            str(key): int(value)
            for key, value in (row.weekday_minutes or {}).items()
            if value is not None
        },
        "auto_shift_unlocked": bool(row.auto_shift_unlocked),
        "planning_mode": row.planning_mode,
        "revision": int(row.revision),
        "last_auto_shift_at": to_utc_iso(row.last_auto_shift_at) if row.last_auto_shift_at else None,
        "persisted": True,
    }


async def get_availability(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> dict[str, Any]:
    await owned_goal(db, user_id, goal_id)
    row = await db.scalar(select(LearningAvailability).where(
        LearningAvailability.user_id == int(user_id),
        LearningAvailability.goal_id == int(goal_id),
    ))
    if row is not None:
        return availability_dict(row, goal_id=goal_id, time_zone=row.time_zone)
    zone, _source = await resolve_analysis_time_zone(db, int(user_id))
    active = await active_route_version(db, user_id, goal_id)
    return availability_dict(
        None,
        goal_id=goal_id,
        time_zone=zone,
        seeded_auto_shift=bool(active and active.auto_shift_unlocked),
    )


async def ensure_availability(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> LearningAvailability:
    row = await db.scalar(select(LearningAvailability).where(
        LearningAvailability.user_id == int(user_id),
        LearningAvailability.goal_id == int(goal_id),
    ))
    if row is not None:
        return row
    await owned_goal(db, user_id, goal_id)
    zone, _source = await resolve_analysis_time_zone(db, int(user_id))
    active = await active_route_version(db, user_id, goal_id)
    row = LearningAvailability(
        user_id=int(user_id),
        goal_id=int(goal_id),
        time_zone=zone,
        default_minutes=DEFAULT_DAILY_MINUTES,
        weekday_minutes={},
        auto_shift_unlocked=bool(active and active.auto_shift_unlocked),
        planning_mode="legacy",
        revision=1,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def update_availability(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    *,
    time_zone: str | None,
    default_minutes: int | None,
    weekday_minutes: dict[str, Any] | None,
    auto_shift_unlocked: bool | None,
    expected_revision: int | None,
) -> dict[str, Any]:
    await lock_user_mutation(db, int(user_id))
    await owned_goal(db, user_id, goal_id)
    row = await db.scalar(select(LearningAvailability).where(
        LearningAvailability.user_id == int(user_id),
        LearningAvailability.goal_id == int(goal_id),
    ))
    if row is None:
        if expected_revision not in {None, 0}:
            raise AvailabilityConflict("AVAILABILITY_REVISION_CHANGED", "学习时间设置已变化，请刷新后重试。")
        row = await ensure_availability(db, user_id, goal_id)
    elif expected_revision is not None and int(row.revision) != int(expected_revision):
        raise AvailabilityConflict("AVAILABILITY_REVISION_CHANGED", "学习时间设置已变化，请刷新后重试。")

    if time_zone is not None:
        row.time_zone = normalize_coach_time_zone(time_zone)
    if default_minutes is not None:
        row.default_minutes = _validate_minutes(default_minutes, field="default_minutes")
    if weekday_minutes is not None:
        row.weekday_minutes = canonical_weekday_minutes(weekday_minutes)
    if auto_shift_unlocked is not None:
        row.auto_shift_unlocked = bool(auto_shift_unlocked)
    row.revision = int(row.revision) + 1
    await record_learning_event(
        db,
        int(user_id),
        "learning.availability.updated",
        source="adaptive_schedule",
        payload={
            "default_minutes": int(row.default_minutes),
            "weekday_minutes": dict(row.weekday_minutes or {}),
            "time_zone": row.time_zone,
            "auto_shift_unlocked": bool(row.auto_shift_unlocked),
            "planning_mode": row.planning_mode,
            "revision": int(row.revision),
        },
        goal_id=int(goal_id),
        dedupe_key=f"learning.availability.updated:{goal_id}:{row.revision}",
    )
    await db.flush()
    return availability_dict(row, goal_id=goal_id, time_zone=row.time_zone)


async def list_overrides(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    *,
    start: date | None = None,
    end: date | None = None,
) -> list[LearningDayOverride]:
    await owned_goal(db, user_id, goal_id)
    query = select(LearningDayOverride).where(
        LearningDayOverride.user_id == int(user_id),
        LearningDayOverride.goal_id == int(goal_id),
    )
    if start is not None:
        query = query.where(LearningDayOverride.local_date >= start)
    if end is not None:
        query = query.where(LearningDayOverride.local_date <= end)
    return list((await db.scalars(query.order_by(LearningDayOverride.local_date))).all())


def override_dict(row: LearningDayOverride) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "goal_id": int(row.goal_id),
        "local_date": row.local_date.isoformat(),
        "available_minutes": int(row.available_minutes),
        "revision": int(row.revision),
    }


async def set_day_override(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    local_date: date,
    *,
    available_minutes: int | None,
    expected_revision: int | None,
) -> dict[str, Any]:
    await lock_user_mutation(db, int(user_id))
    await owned_goal(db, user_id, goal_id)
    row = await db.scalar(select(LearningDayOverride).where(
        LearningDayOverride.user_id == int(user_id),
        LearningDayOverride.goal_id == int(goal_id),
        LearningDayOverride.local_date == local_date,
    ))
    if available_minutes is None:
        if row is None:
            return {
                "goal_id": int(goal_id),
                "local_date": local_date.isoformat(),
                "available_minutes": None,
                "revision": 0,
                "deleted": False,
            }
        if expected_revision is not None and int(row.revision) != int(expected_revision):
            raise AvailabilityConflict("DAY_OVERRIDE_REVISION_CHANGED", "单日时间设置已变化，请刷新后重试。")
        await db.delete(row)
        await record_learning_event(
            db,
            int(user_id),
            "learning.availability.override_removed",
            source="adaptive_schedule",
            payload={"local_date": local_date.isoformat()},
            goal_id=int(goal_id),
            dedupe_key=f"learning.availability.override_removed:{goal_id}:{local_date}:{utc_now_db().isoformat()}",
        )
        await db.flush()
        return {
            "goal_id": int(goal_id),
            "local_date": local_date.isoformat(),
            "available_minutes": None,
            "revision": 0,
            "deleted": True,
        }

    minutes = _validate_minutes(available_minutes, field="available_minutes")
    if row is None:
        if expected_revision not in {None, 0}:
            raise AvailabilityConflict("DAY_OVERRIDE_REVISION_CHANGED", "单日时间设置已变化，请刷新后重试。")
        row = LearningDayOverride(
            user_id=int(user_id),
            goal_id=int(goal_id),
            local_date=local_date,
            available_minutes=minutes,
            revision=1,
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)
    else:
        if expected_revision is not None and int(row.revision) != int(expected_revision):
            raise AvailabilityConflict("DAY_OVERRIDE_REVISION_CHANGED", "单日时间设置已变化，请刷新后重试。")
        row.available_minutes = minutes
        row.revision = int(row.revision) + 1

    await record_learning_event(
        db,
        int(user_id),
        "learning.availability.override_updated",
        source="adaptive_schedule",
        payload={
            "local_date": local_date.isoformat(),
            "available_minutes": minutes,
            "revision": int(row.revision),
        },
        goal_id=int(goal_id),
        dedupe_key=f"learning.availability.override_updated:{goal_id}:{local_date}:{row.revision}",
    )
    await db.flush()
    return override_dict(row)


def capacity_for_date(
    availability: dict[str, Any],
    local_date: date,
    overrides: dict[date, int],
) -> int:
    if local_date in overrides:
        return int(overrides[local_date])
    weekday = str(local_date.weekday())
    weekday_minutes = availability.get("weekday_minutes") or {}
    if weekday in weekday_minutes:
        return int(weekday_minutes[weekday])
    return int(availability.get("default_minutes", DEFAULT_DAILY_MINUTES))


async def adaptive_planning_enabled(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> bool:
    mode = await db.scalar(select(LearningAvailability.planning_mode).where(
        LearningAvailability.user_id == int(user_id),
        LearningAvailability.goal_id == int(goal_id),
    ))
    return mode == "adaptive"


async def activate_adaptive_planning(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    *,
    auto_shift_unlocked: bool,
) -> LearningAvailability:
    row = await ensure_availability(db, user_id, goal_id)
    row.planning_mode = "adaptive"
    row.auto_shift_unlocked = bool(auto_shift_unlocked)
    row.revision = int(row.revision) + 1
    await db.flush()
    return row
