"""Stage B reliable study-time aggregation.

Only explicit recorded Pomodoro.actual_duration and non-voided user-reported
manual entries contribute minutes. planned_duration/duration legacy fallbacks
never become actual time here.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.adaptive_schedule import ManualStudyTimeEntry
from app.models.goal import Goal, Task
from app.models.pomodoro import Pomodoro
from app.services.learning_availability_service import get_availability, owned_goal
from app.services.learning_event_service import record_learning_event
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_db_utc, to_utc, to_utc_iso, utc_now_db


MAX_STUDY_MINUTES = 1440


class StudyTimeConflict(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _valid_minutes(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0 < number <= MAX_STUDY_MINUTES:
        return None
    return round(number, 4)


def reliable_pomodoro(row: Pomodoro) -> bool:
    if str(row.record_origin or "") != "recorded":
        return False
    if str(row.time_basis or "") != "utc":
        return False
    if row.ended_at is None:
        return False
    if _valid_minutes(row.actual_duration) is None:
        return False
    if row.started_at is not None and to_db_utc(row.ended_at) < to_db_utc(row.started_at):
        return False
    return True


def _split_minutes(
    *,
    started_at: datetime | None,
    ended_at: datetime,
    minutes: float,
    zone: ZoneInfo,
) -> dict[date, float]:
    """Allocate active minutes across local days without creating extra minutes.

    When a trusted start exists, distribute actual minutes proportionally over
    the wall-clock interval. If start is missing/degenerate, keep the known
    duration on the trusted end date and expose that precision separately.
    """
    end_utc = to_utc(ended_at)
    if started_at is None:
        return {end_utc.astimezone(zone).date(): round(minutes, 4)}
    start_utc = to_utc(started_at)
    elapsed = (end_utc - start_utc).total_seconds()
    if elapsed <= 0:
        return {end_utc.astimezone(zone).date(): round(minutes, 4)}

    result: dict[date, float] = defaultdict(float)
    cursor = start_utc
    while cursor < end_utc:
        local = cursor.astimezone(zone)
        next_local_midnight = datetime.combine(
            local.date() + timedelta(days=1),
            time.min,
            tzinfo=zone,
        )
        boundary = min(end_utc, next_local_midnight.astimezone(start_utc.tzinfo))
        segment_seconds = max(0.0, (boundary - cursor).total_seconds())
        result[local.date()] += minutes * (segment_seconds / elapsed)
        cursor = boundary
    rounded = {day: round(value, 4) for day, value in result.items()}
    # Preserve the exact source total after per-day rounding.
    drift = round(minutes - sum(rounded.values()), 4)
    if rounded and drift:
        last = max(rounded)
        rounded[last] = round(rounded[last] + drift, 4)
    return rounded


def manual_entry_dict(row: ManualStudyTimeEntry) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "goal_id": int(row.goal_id),
        "task_id": int(row.task_id) if row.task_id else None,
        "roadmap_node_key": row.roadmap_node_key,
        "local_date": row.local_date.isoformat(),
        "started_at": to_utc_iso(row.started_at) if row.started_at else None,
        "ended_at": to_utc_iso(row.ended_at) if row.ended_at else None,
        "minutes": int(row.minutes),
        "time_precision": row.time_precision,
        "note": row.note,
        "client_record_id": row.client_record_id,
        "voided_at": to_utc_iso(row.voided_at) if row.voided_at else None,
        "revision": int(row.revision),
        "source": "user_reported",
    }


async def _owned_task(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    task_id: int,
) -> Task:
    task = await db.scalar(select(Task).join(Goal).where(
        Task.id == int(task_id),
        Task.goal_id == int(goal_id),
        Goal.user_id == int(user_id),
    ))
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


async def _active_route_node_keys(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> set[str]:
    from app.models.learning_roadmap import LearningRoadmapVersion

    row = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == int(user_id),
        LearningRoadmapVersion.goal_id == int(goal_id),
        LearningRoadmapVersion.status == "active",
    ))
    if row is None or not isinstance(row.stages_nodes_snapshot, dict):
        return set()
    return {
        str(node.get("key"))
        for stage in row.stages_nodes_snapshot.get("stages", [])
        for node in stage.get("nodes", [])
        if node.get("key")
    }


async def _reliable_user_pomodoros(
    db: AsyncSession,
    user_id: int,
    *,
    start_utc: datetime,
    end_utc: datetime,
) -> list[Pomodoro]:
    query = select(Pomodoro).where(
        Pomodoro.user_id == int(user_id),
        Pomodoro.record_origin == "recorded",
        Pomodoro.time_basis == "utc",
        Pomodoro.ended_at.is_not(None),
        Pomodoro.actual_duration.is_not(None),
        Pomodoro.ended_at > to_db_utc(start_utc - timedelta(days=1)),
        func.coalesce(Pomodoro.started_at, Pomodoro.ended_at) < to_db_utc(end_utc + timedelta(days=1)),
    )
    return [row for row in (await db.scalars(query)).all() if reliable_pomodoro(row)]


def _intervals_overlap(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> bool:
    return to_utc(a_start) < to_utc(b_end) and to_utc(b_start) < to_utc(a_end)


async def create_manual_time(
    db: AsyncSession,
    user_id: int,
    *,
    goal_id: int,
    task_id: int | None,
    roadmap_node_key: str | None,
    local_date: date | None,
    started_at: datetime | None,
    ended_at: datetime | None,
    minutes: int | None,
    note: str | None,
    client_record_id: str,
) -> dict[str, Any]:
    await lock_user_mutation(db, int(user_id))
    await owned_goal(db, user_id, goal_id)

    existing = await db.scalar(select(ManualStudyTimeEntry).where(
        ManualStudyTimeEntry.user_id == int(user_id),
        ManualStudyTimeEntry.client_record_id == client_record_id,
    ))
    if existing is not None:
        if int(existing.goal_id) != int(goal_id):
            raise StudyTimeConflict("MANUAL_TIME_ID_REUSED", "该补记标识已用于其他目标。")
        return {"created": False, "entry": manual_entry_dict(existing)}

    task = None
    if task_id is not None:
        task = await _owned_task(db, user_id, goal_id, task_id)
        if roadmap_node_key and task.roadmap_node_key and task.roadmap_node_key != roadmap_node_key:
            raise HTTPException(status_code=422, detail="任务与路线节点不匹配")
        roadmap_node_key = roadmap_node_key or task.roadmap_node_key
    if roadmap_node_key:
        allowed = await _active_route_node_keys(db, user_id, goal_id)
        if roadmap_node_key not in allowed:
            raise HTTPException(status_code=422, detail="路线节点不属于当前已确认路线")

    availability = await get_availability(db, user_id, goal_id)
    zone = ZoneInfo(availability["time_zone"])

    has_start = started_at is not None
    has_end = ended_at is not None
    if has_start != has_end:
        raise HTTPException(status_code=422, detail="手动时间的 started_at 与 ended_at 必须同时提供")

    if started_at is not None and ended_at is not None:
        start_db = to_db_utc(started_at)
        end_db = to_db_utc(ended_at)
        if end_db <= start_db:
            raise HTTPException(status_code=422, detail="结束时间必须晚于开始时间")
        elapsed_minutes = (end_db - start_db).total_seconds() / 60
        if not 0 < elapsed_minutes <= MAX_STUDY_MINUTES:
            raise HTTPException(status_code=422, detail="单条手动学习时间必须在 1–1440 分钟内")
        actual_minutes = int(round(elapsed_minutes)) if minutes is None else int(minutes)
        if not 0 < actual_minutes <= MAX_STUDY_MINUTES:
            raise HTTPException(status_code=422, detail="minutes 必须在 1–1440 分钟内")
        if minutes is not None and abs(actual_minutes - elapsed_minutes) > 2:
            raise HTTPException(status_code=422, detail="minutes 与起止时间不一致")
        derived_date = to_utc(start_db).astimezone(zone).date()
        if local_date is not None and local_date != derived_date:
            raise HTTPException(status_code=422, detail="local_date 与开始时间所在本地日期不一致")
        local_date = derived_date
        precision = "interval"

        # Block overlap with any trusted Pomodoro, regardless of goal: one user
        # cannot spend the same wall-clock minutes twice.
        pomodoros = await _reliable_user_pomodoros(
            db,
            user_id,
            start_utc=to_utc(start_db),
            end_utc=to_utc(end_db),
        )
        for pom in pomodoros:
            pom_end = to_db_utc(pom.ended_at)
            pom_minutes = float(_valid_minutes(pom.actual_duration) or 0)
            pom_start = to_db_utc(pom.started_at) if pom.started_at else (
                pom_end - timedelta(minutes=pom_minutes)
            )
            if _intervals_overlap(start_db, end_db, pom_start, pom_end):
                raise StudyTimeConflict(
                    "MANUAL_TIME_OVERLAPS_POMODORO",
                    "这段时间与已记录的番茄钟重叠，请不要重复补记。",
                )
        manual_rows = (await db.scalars(select(ManualStudyTimeEntry).where(
            ManualStudyTimeEntry.user_id == int(user_id),
            ManualStudyTimeEntry.voided_at.is_(None),
            ManualStudyTimeEntry.started_at.is_not(None),
            ManualStudyTimeEntry.ended_at.is_not(None),
            ManualStudyTimeEntry.ended_at > start_db,
            ManualStudyTimeEntry.started_at < end_db,
        ))).all()
        if manual_rows:
            raise StudyTimeConflict(
                "MANUAL_TIME_OVERLAPS_MANUAL",
                "这段时间与已有手动补记重叠，请先修改或撤销原记录。",
            )
    else:
        if minutes is None or local_date is None:
            raise HTTPException(
                status_code=422,
                detail="不提供起止时间时，必须同时提供 local_date 和明确 minutes",
            )
        actual_minutes = int(minutes)
        if not 0 < actual_minutes <= MAX_STUDY_MINUTES:
            raise HTTPException(status_code=422, detail="minutes 必须在 1–1440 分钟内")
        precision = "date_total"
        local_start = datetime.combine(local_date, time.min, tzinfo=zone)
        local_end = datetime.combine(local_date + timedelta(days=1), time.min, tzinfo=zone)
        candidate_pomodoros = await _reliable_user_pomodoros(
            db,
            user_id,
            start_utc=local_start.astimezone(ZoneInfo("UTC")),
            end_utc=local_end.astimezone(ZoneInfo("UTC")),
        )
        day_pomodoros = [
            row for row in candidate_pomodoros
            if local_date in _split_minutes(
                started_at=row.started_at,
                ended_at=row.ended_at,
                minutes=float(_valid_minutes(row.actual_duration) or 0),
                zone=zone,
            )
        ]
        day_manual = await db.scalar(select(func.count(ManualStudyTimeEntry.id)).where(
            ManualStudyTimeEntry.user_id == int(user_id),
            ManualStudyTimeEntry.local_date == local_date,
            ManualStudyTimeEntry.voided_at.is_(None),
        ))
        if day_pomodoros or int(day_manual or 0) > 0:
            raise StudyTimeConflict(
                "MANUAL_TIME_DATE_TOTAL_NEEDS_INTERVAL",
                "这一天已有计时记录；为避免重复累计，请填写这次补记的开始和结束时间。",
            )
        start_db = None
        end_db = None

    row = ManualStudyTimeEntry(
        user_id=int(user_id),
        goal_id=int(goal_id),
        task_id=int(task.id) if task else None,
        roadmap_node_key=roadmap_node_key,
        local_date=local_date,
        started_at=start_db,
        ended_at=end_db,
        minutes=actual_minutes,
        time_precision=precision,
        note=(note or "").strip()[:2000] or None,
        client_record_id=client_record_id,
        revision=1,
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    await record_learning_event(
        db,
        int(user_id),
        "study_time.manual.created",
        source="adaptive_schedule",
        payload={
            "manual_entry_id": int(row.id),
            "minutes": int(row.minutes),
            "local_date": row.local_date.isoformat(),
            "time_precision": row.time_precision,
            "roadmap_node_key": row.roadmap_node_key,
        },
        goal_id=int(goal_id),
        task_id=int(task.id) if task else None,
        dedupe_key=f"study_time.manual.created:{row.id}",
    )
    return {"created": True, "entry": manual_entry_dict(row)}


async def void_manual_time(
    db: AsyncSession,
    user_id: int,
    entry_id: int,
) -> dict[str, Any]:
    await lock_user_mutation(db, int(user_id))
    row = await db.scalar(select(ManualStudyTimeEntry).where(
        ManualStudyTimeEntry.id == int(entry_id),
        ManualStudyTimeEntry.user_id == int(user_id),
    ))
    if row is None:
        raise HTTPException(status_code=404, detail="手动学习时间记录不存在")
    if row.voided_at is None:
        row.voided_at = utc_now_db()
        row.revision = int(row.revision) + 1
        await record_learning_event(
            db,
            int(user_id),
            "study_time.manual.voided",
            source="adaptive_schedule",
            payload={"manual_entry_id": int(row.id), "revision": int(row.revision)},
            goal_id=int(row.goal_id),
            task_id=int(row.task_id) if row.task_id else None,
            dedupe_key=f"study_time.manual.voided:{row.id}",
        )
        await db.flush()
    return manual_entry_dict(row)


async def aggregate_goal_time(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
    *,
    start: date,
    end: date,
    time_zone: str,
) -> dict[str, Any]:
    await owned_goal(db, user_id, goal_id)
    if end < start:
        raise HTTPException(status_code=422, detail="结束日期不能早于开始日期")
    zone = ZoneInfo(time_zone)
    local_start = datetime.combine(start, time.min, tzinfo=zone)
    local_end = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone)
    query_start = to_db_utc(local_start)
    query_end = to_db_utc(local_end)

    task_rows = (await db.scalars(select(Task).join(Goal).where(
        Goal.user_id == int(user_id),
        Task.goal_id == int(goal_id),
    ))).all()
    task_map = {int(task.id): task for task in task_rows}
    task_ids = set(task_map)

    # Include rows with unknown actual time so the UI can explicitly report
    # "actual unknown" instead of quietly treating them as zero.
    pomodoros = (await db.scalars(select(Pomodoro).where(
        Pomodoro.user_id == int(user_id),
        Pomodoro.task_id.in_(task_ids) if task_ids else Pomodoro.id == -1,
        func.coalesce(Pomodoro.ended_at, Pomodoro.started_at, Pomodoro.created_at) >= query_start - timedelta(days=1),
        func.coalesce(Pomodoro.started_at, Pomodoro.ended_at, Pomodoro.created_at) < query_end + timedelta(days=1),
    ))).all()

    daily: dict[date, dict[str, Any]] = {
        start + timedelta(days=offset): {
            "recorded_minutes": 0.0,
            "manual_minutes": 0.0,
            "actual_minutes": 0.0,
            "unknown_actual_records": 0,
            "interrupted_minutes": 0.0,
            "distracted_minutes": 0.0,
        }
        for offset in range((end - start).days + 1)
    }
    task_minutes: dict[int, float] = defaultdict(float)
    unknown_total = 0
    reliable_count = 0

    for row in pomodoros:
        task = task_map.get(int(row.task_id)) if row.task_id else None
        if task is None:
            continue
        occurred = row.ended_at or row.started_at or row.created_at
        if not reliable_pomodoro(row):
            if occurred:
                local_day = to_utc(occurred).astimezone(zone).date()
                if local_day in daily:
                    daily[local_day]["unknown_actual_records"] += 1
                    unknown_total += 1
            continue
        actual = float(_valid_minutes(row.actual_duration) or 0)
        allocation = _split_minutes(
            started_at=row.started_at,
            ended_at=row.ended_at,
            minutes=actual,
            zone=zone,
        )
        reliable_count += 1
        task_minutes[int(task.id)] += actual
        for local_day, value in allocation.items():
            if local_day not in daily:
                continue
            daily[local_day]["recorded_minutes"] += value
            daily[local_day]["actual_minutes"] += value
            if not row.completed:
                daily[local_day]["interrupted_minutes"] += value
            if row.stop_reason == "distracted":
                daily[local_day]["distracted_minutes"] += value

    manual_rows = (await db.scalars(select(ManualStudyTimeEntry).where(
        ManualStudyTimeEntry.user_id == int(user_id),
        ManualStudyTimeEntry.goal_id == int(goal_id),
        ManualStudyTimeEntry.voided_at.is_(None),
        ManualStudyTimeEntry.local_date >= start - timedelta(days=1),
        ManualStudyTimeEntry.local_date <= end,
    ))).all()
    for row in manual_rows:
        if row.started_at is not None and row.ended_at is not None:
            allocation = _split_minutes(
                started_at=row.started_at,
                ended_at=row.ended_at,
                minutes=float(row.minutes),
                zone=zone,
            )
        else:
            allocation = {row.local_date: float(row.minutes)}
        if row.task_id:
            task_minutes[int(row.task_id)] += float(row.minutes)
        for local_day, value in allocation.items():
            if local_day not in daily:
                continue
            daily[local_day]["manual_minutes"] += value
            daily[local_day]["actual_minutes"] += value

    # User-owned, reliable but unassigned time is visible separately and never
    # silently attributed to this goal or a route node.
    unassigned = 0.0
    user_poms = await _reliable_user_pomodoros(
        db,
        user_id,
        start_utc=local_start.astimezone(ZoneInfo("UTC")),
        end_utc=local_end.astimezone(ZoneInfo("UTC")),
    )
    for row in user_poms:
        if row.task_id is not None:
            continue
        allocation = _split_minutes(
            started_at=row.started_at,
            ended_at=row.ended_at,
            minutes=float(_valid_minutes(row.actual_duration) or 0),
            zone=zone,
        )
        unassigned += sum(value for day, value in allocation.items() if start <= day <= end)

    daily_out = []
    for local_day in sorted(daily):
        item = daily[local_day]
        daily_out.append({
            "local_date": local_day.isoformat(),
            **{key: round(float(value), 2) if isinstance(value, float) else value for key, value in item.items()},
        })

    return {
        "goal_id": int(goal_id),
        "time_zone": time_zone,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "daily": daily_out,
        "task_minutes": {str(key): round(value, 2) for key, value in sorted(task_minutes.items())},
        "reliable_pomodoro_count": reliable_count,
        "manual_entry_count": len(manual_rows),
        "unknown_actual_records": unknown_total,
        "unassigned_minutes": round(unassigned, 2),
        "limitations": [
            "planned_duration 和历史 duration 不会替代 actual_duration。",
            "未归属 Task 的可靠番茄钟只显示为未归属学习时间，不自动计入本目标。",
            "手动补记标记为用户自报，不会生成技能掌握证据。",
        ],
    }


async def goal_task_recorded_pomodoro_totals(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> dict[int, float]:
    """High-confidence task totals from recorded Pomodoro.actual_duration only."""
    await owned_goal(db, user_id, goal_id)
    task_ids = set((await db.scalars(select(Task.id).join(Goal).where(
        Goal.user_id == int(user_id),
        Task.goal_id == int(goal_id),
    ))).all())
    totals: dict[int, float] = defaultdict(float)
    if task_ids:
        rows = (await db.scalars(select(Pomodoro).where(
            Pomodoro.user_id == int(user_id),
            Pomodoro.task_id.in_(task_ids),
        ))).all()
        for row in rows:
            if reliable_pomodoro(row):
                totals[int(row.task_id)] += float(_valid_minutes(row.actual_duration) or 0)
    return {task_id: round(minutes, 2) for task_id, minutes in totals.items()}


async def goal_task_actual_totals(
    db: AsyncSession,
    user_id: int,
    goal_id: int,
) -> dict[int, float]:
    """Return all traceable actual minutes by owned task without a lookback cutoff."""
    await owned_goal(db, user_id, goal_id)
    tasks = (await db.scalars(select(Task).join(Goal).where(
        Goal.user_id == int(user_id),
        Task.goal_id == int(goal_id),
    ))).all()
    task_ids = {int(task.id) for task in tasks}
    totals = defaultdict(float, await goal_task_recorded_pomodoro_totals(
        db, user_id, goal_id,
    ))
    if task_ids:
        manual_rows = (await db.scalars(select(ManualStudyTimeEntry).where(
            ManualStudyTimeEntry.user_id == int(user_id),
            ManualStudyTimeEntry.goal_id == int(goal_id),
            ManualStudyTimeEntry.task_id.in_(task_ids),
            ManualStudyTimeEntry.voided_at.is_(None),
        ))).all()
        for row in manual_rows:
            totals[int(row.task_id)] += float(row.minutes)
    return {task_id: round(minutes, 2) for task_id, minutes in totals.items()}
