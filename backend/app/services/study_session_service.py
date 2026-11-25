"""A06 authoritative, user-scoped learning-session lifecycle.

Call session mutations only inside one short user-serialized DB transaction.
GET is intentionally read-only and hides abandoned (>3h idle) sessions.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatTurn
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.pomodoro import Pomodoro
from app.models.session import StudySession
from app.services.review_schedule_identity import ensure_review_schedule
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db


SESSION_IDLE_LIMIT = timedelta(hours=3)
MINIMUM_REVIEW_SECONDS = 5 * 60


def _last_activity(session: StudySession) -> datetime | None:
    return session.last_active_at or session.started_at or session.created_at


def is_session_live(session: StudySession, *, now: datetime | None = None) -> bool:
    if session.ended_at is not None:
        return False
    last = _last_activity(session)
    return last is not None and (now or utc_now_db()) - last < SESSION_IDLE_LIMIT


async def active_session(
    db: AsyncSession, user_id: int, *, now: datetime | None = None,
) -> StudySession | None:
    """Read-only: return current session unless it is already timed out."""
    session = await db.scalar(select(StudySession).where(
        StudySession.user_id == user_id,
        StudySession.ended_at.is_(None),
    ).order_by(StudySession.started_at.desc(), StudySession.id.desc()))
    return session if session and is_session_live(session, now=now) else None


def serialized_session(session: StudySession) -> dict:
    return {
        "id": session.id, "task_id": session.task_id,
        "chapter_id": session.chapter_id, "session_type": session.session_type,
        "started_at": to_utc_iso(session.started_at) if session.started_at else None,
        "ended_at": to_utc_iso(session.ended_at) if session.ended_at else None,
        "last_active_at": to_utc_iso(session.last_active_at) if session.last_active_at else None,
        "end_reason": session.end_reason,
        "summary": session.summary, "ai_feedback": session.ai_feedback,
        "created_at": to_utc_iso(session.created_at) if session.created_at else None,
    }


async def owned_task(
    db: AsyncSession, user_id: int, task_id: int,
) -> Task:
    task = await db.scalar(select(Task).join(
        Goal, Task.goal_id == Goal.id,
    ).where(Task.id == task_id, Goal.user_id == user_id))
    if not task:
        raise HTTPException(404, "任务不存在")
    return task


async def close_active_session(
    db: AsyncSession, user_id: int, session: StudySession, reason: str, *,
    now: datetime | None = None,
) -> None:
    """Already user locked. Closing never directly completes an unconfirmed task."""
    if session.ended_at is not None:
        return
    current = now or utc_now_db()
    last = _last_activity(session) or current
    ended = last if reason == "timeout" else current
    if session.started_at is not None and ended < session.started_at:
        ended = session.started_at
    session.ended_at = ended
    session.last_active_at = last
    session.end_reason = reason

    elapsed = max(0, (ended - (session.started_at or ended)).total_seconds())
    if session.chapter_id is not None and (
        reason in ("completed", "evaluated") or elapsed >= MINIMUM_REVIEW_SECONDS
    ):
        await ensure_review_schedule(
            db, user_id=user_id, item_type="chapter", item_id=int(session.chapter_id),
            scheduled_date=ended + timedelta(days=1), interval_days=1,
            ease_factor=250, repetitions=0, status="pending",
        )
    await db.flush()


async def start_task_session(
    db: AsyncSession, user_id: int, task_id: int, *,
    session_type: str = "new_learning", source: str = "goals",
    now: datetime | None = None,
    already_locked: bool = False,
) -> tuple[StudySession, Task, dict | None]:
    """Exclusive active session; switching task ends previous but does not complete it."""
    if not already_locked:
        await lock_user_mutation(db, user_id)
    current = now or utc_now_db()
    task = await owned_task(db, user_id, task_id)
    if task.status == "completed":
        raise HTTPException(409, "任务已完成，不能再开始本任务")
    previous = await db.scalar(select(StudySession).where(
        StudySession.user_id == user_id,
        StudySession.ended_at.is_(None),
    ).order_by(StudySession.started_at.desc(), StudySession.id.desc()))
    ended_info = None
    if previous:
        if is_session_live(previous, now=current) and previous.task_id == task.id:
            previous.last_active_at = current
            await db.flush()
            await db.refresh(task)
            return previous, task, None
        former_task_id = previous.task_id
        former_title = None
        if former_task_id:
            former_title = await db.scalar(select(Task.title).where(
                Task.id == former_task_id,
            ))
        reason = "switched" if is_session_live(previous, now=current) else "timeout"
        await close_active_session(db, user_id, previous, reason, now=current)
        ended_info = {
            "id": int(previous.id), "task_id": former_task_id,
            "task_title": former_title or "",
            "end_reason": reason,
        }
    session = StudySession(
        user_id=user_id, task_id=task.id, chapter_id=task.chapter_id,
        session_type=session_type, started_at=current, last_active_at=current,
    )
    db.add(session)
    if task.status == "pending":
        task.status = "in_progress"
    await db.flush()
    await db.refresh(session)
    await db.refresh(task)
    from app.services.coach_proactivity_service import refresh_proactivity_schedule
    await refresh_proactivity_schedule(db, user_id, now=current)
    return session, task, ended_info


async def touch_active_session(
    db: AsyncSession, user_id: int, session_id: int,
    *, now: datetime | None = None, already_locked: bool = False,
) -> StudySession:
    if not already_locked:
        await lock_user_mutation(db, user_id)
    session = await db.scalar(select(StudySession).where(
        StudySession.id == session_id, StudySession.user_id == user_id,
    ))
    current = now or utc_now_db()
    if not session or not is_session_live(session, now=current):
        raise HTTPException(409, {
            "code": "STUDY_SESSION_ENDED",
            "message": "这段学习已经结束或超时",
        })
    session.last_active_at = current
    await db.flush()
    return session


async def expire_inactive_sessions(db: AsyncSession, *, now: datetime | None = None) -> int:
    """Worker call: close stale active rows using last activity, not wall clock now."""
    current = now or utc_now_db()
    # Discover identifiers read-only, then acquire the user lock before rechecking.
    candidates = (await db.execute(select(
        StudySession.id, StudySession.user_id,
    ).where(
        StudySession.ended_at.is_(None),
        StudySession.last_active_at <= current - SESSION_IDLE_LIMIT,
    ).order_by(StudySession.user_id, StudySession.id))).all()
    if candidates:
        await db.rollback()  # release the read transaction before user writes
    expired = 0
    for session_id, user_id in candidates:
        await lock_user_mutation(db, user_id)
        row = await db.get(StudySession, session_id, populate_existing=True)
        if row and not is_session_live(row, now=current):
            await close_active_session(db, user_id, row, "timeout", now=current)
            expired += 1
        await db.commit()
    return expired


async def session_task_context(
    db: AsyncSession, user_id: int, session: StudySession,
) -> dict:
    result = await db.execute(select(
        Task.title,
        Task.chapter_id,
        func.coalesce(Chapter.material_id, Goal.material_id).label("material_id"),
        Chapter.title.label("chapter_title"),
        Material.title.label("material_title"),
    ).join(Goal, Goal.id == Task.goal_id)
     .outerjoin(Chapter, Chapter.id == Task.chapter_id)
     .outerjoin(Material, Material.id == func.coalesce(Chapter.material_id, Goal.material_id))
     .where(Task.id == session.task_id, Goal.user_id == user_id))
    row = result.one_or_none()
    if not row:
        return {
            "id": session.task_id, "title": "",
            "chapter_id": session.chapter_id, "chapter_title": None,
            "material_id": None, "material_title": None,
        }
    return {
        "id": session.task_id, "title": row.title,
        "chapter_id": row.chapter_id,
        "chapter_title": row.chapter_title,
        "material_id": row.material_id,
        "material_title": row.material_title,
    }


async def session_recap(
    db: AsyncSession, user_id: int, session: StudySession,
) -> dict:
    stop = session.ended_at or utc_now_db()
    start = session.started_at or stop
    minutes = round(max(0, (stop - start).total_seconds()) / 60, 1)
    pomodoros = int(await db.scalar(select(func.count(Pomodoro.id)).where(
        Pomodoro.user_id == user_id,
        Pomodoro.session_id == session.id,
        Pomodoro.completed.is_(True),
    )) or 0)
    focus_minutes = float(await db.scalar(select(func.coalesce(func.sum(Pomodoro.actual_duration), 0)).where(
        Pomodoro.user_id == user_id, Pomodoro.session_id == session.id,
        Pomodoro.completed.is_(True),
    )) or 0)
    turns = await db.execute(select(ChatTurn.conversation_id).where(
        ChatTurn.user_id == user_id, ChatTurn.study_session_id == session.id,
    ).order_by(ChatTurn.updated_at.desc(), ChatTurn.id.desc()))
    ids = list(turns.scalars())
    from app.services.evaluation_service import latest_session_evaluation
    evaluation = await latest_session_evaluation(db, user_id, int(session.id))
    return {
        "minutes": minutes, "focus_minutes": focus_minutes,
        "pomodoros": pomodoros, "chat_turns": len(ids),
        "conversation_id": next((item for item in ids if item), None),
        "evaluation": evaluation, "end_reason": session.end_reason,
    }
