"""Conservative, evidence-based dependency reminder. No content or model analysis."""
from __future__ import annotations
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select, or_
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.coach_notice import CoachNoticeState
from app.models.goal import Goal, Task
from app.models.question import ReviewSchedule
from app.models.progress import OutputEvaluation
from app.utils.utc import utc_now_db

GAP = timedelta(minutes=15)
ACK_INTERVAL = timedelta(days=7)

def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)

def daily_chat_seconds(timestamps, *, start, end, zone) -> dict:
    """Union adjacent user-message intervals; never count idle gaps or parallel chats twice."""
    start, end = _aware(start), _aware(end)
    totals = {}
    times = sorted({_aware(value) for value in timestamps if value is not None})
    for left, right in zip(times, times[1:]):
        if right - left > GAP:
            continue
        left, right = max(left, start), min(right, end)
        while left < right:
            day = left.astimezone(zone).date()
            midnight = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
            stop = min(right, midnight)
            totals[day] = totals.get(day, 0) + (stop - left).total_seconds()
            left = stop
    return totals

async def _learning_increased(db, user_id, start, end):
    if await db.scalar(select(Task.id).join(Goal, Goal.id == Task.goal_id).where(
        Goal.user_id == user_id, Task.status == "completed", Task.completed_at >= start,
        Task.completed_at <= end).limit(1)):
        return True
    if await db.scalar(select(ReviewSchedule.id).where(ReviewSchedule.user_id == user_id, or_(
        (ReviewSchedule.completed_at >= start) & (ReviewSchedule.completed_at <= end),
        (ReviewSchedule.last_review_at >= start) & (ReviewSchedule.last_review_at <= end))).limit(1)):
        return True
    return bool(await db.scalar(select(OutputEvaluation.id).where(OutputEvaluation.user_id == user_id,
        OutputEvaluation.created_at >= start, OutputEvaluation.created_at <= end).limit(1)))

async def dependency_notice_due(db, user_id: int, *, now=None, time_zone=None) -> bool:
    now = _aware(now or utc_now_db())
    state = await db.get(CoachNoticeState, user_id)
    if state is not None and now - _aware(state.dependency_ack_at) < ACK_INTERVAL:
        return False
    if time_zone is None:
        time_zone = await db.scalar(select(CoachPreference.time_zone).where(CoachPreference.user_id == user_id))
    try:
        zone = ZoneInfo(time_zone or "UTC")
    except (KeyError, ValueError):
        zone = ZoneInfo("UTC")
    today = now.astimezone(zone).date()
    days = [today - timedelta(days=offset) for offset in reversed(range(7))]
    start = datetime.combine(days[0], time.min, zone).astimezone(timezone.utc)
    timestamps = (await db.scalars(select(ChatMessage.created_at).join(
        ChatConversation, ChatConversation.id == ChatMessage.conversation_id).where(
            ChatConversation.user_id == user_id, ChatMessage.role == "user",
            ChatMessage.status == "completed", ChatMessage.created_at >= (start - GAP).replace(tzinfo=None),
            ChatMessage.created_at <= now.replace(tzinfo=None)).order_by(ChatMessage.created_at))).all()
    totals = daily_chat_seconds(timestamps, start=start, end=now, zone=zone)
    heavy_days = [day for day in days if totals.get(day, 0) > 4 * 3600]
    seven_days = all(totals.get(day, 0) > 2 * 3600 for day in days)
    if not heavy_days and not seven_days:
        return False
    # A single heavy day's evidence window begins on that local day. A weekly
    # pattern requires no new evidence throughout the seven local days.
    since = datetime.combine(heavy_days[-1], time.min, zone).astimezone(timezone.utc) if heavy_days else start
    return not await _learning_increased(db, user_id, since.replace(tzinfo=None), now.replace(tzinfo=None))

async def acknowledge_dependency_notice(db, user_id: int, *, now=None) -> bool:
    now = _aware(now or utc_now_db()).replace(tzinfo=None)
    if not await dependency_notice_due(db, user_id, now=now):
        return False
    if db.bind.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        from sqlalchemy.dialects.postgresql import insert
    statement = insert(CoachNoticeState).values(user_id=user_id, dependency_ack_at=now)
    statement = statement.on_conflict_do_update(index_elements=["user_id"],
        set_={"dependency_ack_at": now}, where=CoachNoticeState.dependency_ack_at <= now - ACK_INTERVAL
        ).returning(CoachNoticeState.user_id)
    claimed = (await db.execute(statement)).scalar_one_or_none() is not None
    await db.flush()
    return claimed
