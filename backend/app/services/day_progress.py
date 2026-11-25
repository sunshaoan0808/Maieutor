"""Read-only local-day learning feedback; never creates reviews or evidence."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.learning_event import LearningEvent
from app.models.material import Chapter
from app.models.progress import OutputEvaluation
from app.models.question import ReviewSchedule
from app.services.behavior_evidence_service import read_focus_evidence, resolve_analysis_time_zone, summarize_focus
from app.services.chapter_mastery_service import concepts_lit_between
from app.services.coach_time_service import local_day_utc_bounds
from app.services.review_due_count import count_due_reviews
from app.services.review_stats import review_activity
from app.utils.utc import utc_now_db


async def day_task_counts(db: AsyncSession, user_id: int, day: date) -> tuple[int, int]:
    total, done = (await db.execute(select(
        func.count(Task.id), func.count(Task.id).filter(Task.status == "completed"),
    ).join(Goal, Goal.id == Task.goal_id).where(
        Goal.user_id == user_id, Task.planned_date == day,
    ))).one()
    return int(done or 0), int(total or 0)


async def completion_event(db: AsyncSession, user_id: int, day: date) -> bool:
    return bool(await db.scalar(select(LearningEvent.id).where(
        LearningEvent.user_id == user_id,
        LearningEvent.event_type == "day.tasks_all_completed",
        LearningEvent.dedupe_key == f"day.tasks_all_completed:{day.isoformat()}",
    ).limit(1)))


async def get_day_progress(db: AsyncSession, user_id: int, *, day: str = "today",
                           now: datetime | None = None) -> dict:
    now = now or utc_now_db()
    zone, _ = await resolve_analysis_time_zone(db, user_id)
    local_day, start, end = local_day_utc_bounds(now, time_zone=zone)
    if day == "yesterday":
        # A local-day boundary rather than subtracting 24 hours (DST).
        local_day, start, end = local_day_utc_bounds(start - timedelta(microseconds=1), time_zone=zone)
    elif day != "today":
        raise ValueError("day must be today or yesterday")

    focus, truncated = await read_focus_evidence(db, user_id, time_zone=zone, now=now, start=start, end=end)
    metrics = summarize_focus(focus)
    reviews = await review_activity(db, user_id, start_utc=start, end_utc=end)
    evaluations = [{
        "id": evaluation.id, "task_title": title, "score": evaluation.score, "verdict": evaluation.verdict,
    } for evaluation, title in (await db.execute(
        select(OutputEvaluation, Task.title).outerjoin(Task, Task.id == OutputEvaluation.task_id)
        .where(OutputEvaluation.user_id == user_id, OutputEvaluation.created_at >= start,
               OutputEvaluation.created_at < end).order_by(OutputEvaluation.created_at)
    )).all()]

    quizzes = [{
        "id": attempt.id, "chapter_title": title, "score": attempt.score,
    } for attempt, title in (await db.execute(
        select(ChapterQuizAttempt, Chapter.title).outerjoin(Chapter, Chapter.id == ChapterQuizAttempt.chapter_id)
        .where(ChapterQuizAttempt.user_id == user_id, ChapterQuizAttempt.status == "completed",
               ChapterQuizAttempt.submitted_at >= start, ChapterQuizAttempt.submitted_at < end)
        .order_by(ChapterQuizAttempt.submitted_at)
    )).all()]

    done, total = await day_task_counts(db, user_id, local_day)
    # Count current task state, not the number of completion events (undo/retry).
    goal_changes = []
    goal_rows = (await db.execute(select(
        Goal.id, Goal.title, func.count(Task.id),
        func.count(Task.id).filter(Task.status == "completed"),
        func.count(Task.id).filter(Task.status == "completed", Task.completed_at >= start, Task.completed_at < end),
    ).join(Task, Task.goal_id == Goal.id).where(Goal.user_id == user_id).group_by(Goal.id, Goal.title))).all()
    for goal_id, title, all_tasks, completed, completed_today in goal_rows:
        if all_tasks and completed_today:
            goal_changes.append({"goal_id": goal_id, "name": title,
                                 "before": round((completed - completed_today) / all_tasks * 100),
                                 "after": round(completed / all_tasks * 100)})
    goal_changes.sort(key=lambda row: row["after"] - row["before"], reverse=True)

    # The same eligible focus dates as the profile streak, without updating the profile.
    history, history_truncated = await read_focus_evidence(db, user_id, time_zone=zone, now=now, end=end)
    dates = {date.fromisoformat(record.local_date) for record in history if record.included and record.local_date}
    cursor = local_day if local_day in dates else local_day - timedelta(days=1)
    streak = 0
    while cursor in dates:
        streak += 1
        cursor -= timedelta(days=1)

    tomorrow, next_start, next_end = local_day_utc_bounds(end, time_zone=zone)
    tomorrow_reviews = int(await db.scalar(select(func.count(ReviewSchedule.id)).where(
        ReviewSchedule.user_id == user_id, ReviewSchedule.status == "pending",
        ReviewSchedule.is_archived.is_(False), ReviewSchedule.scheduled_date >= next_start,
        ReviewSchedule.scheduled_date < next_end,
    )) or 0)
    next_task = (await db.execute(select(Task.id, Task.title).join(Goal).where(
        Goal.user_id == user_id, Task.planned_date == tomorrow, Task.status != "completed",
    ).order_by(Task.id).limit(1))).first()
    concepts_lit = await concepts_lit_between(db, user_id, start, end)
    activity_events = (await db.scalars(select(LearningEvent).where(
        LearningEvent.user_id == user_id, LearningEvent.timestamp >= start, LearningEvent.timestamp < end,
        LearningEvent.event_type.in_(("task.completed", "practice.answered", "study.completed")),
    ))).all()
    has_activity_event = any(not (event.event_data or {}).get("revoked") and not (event.event_data or {}).get("retracted") for event in activity_events)

    return {
        "day": local_day.isoformat(), "time_zone": zone,
        "focus_minutes": round(metrics["actual_minutes"] or 0, 1),
        "pomodoros": metrics["completed_count"], "reviews": reviews,
        "evaluations": evaluations, "quizzes": quizzes,
        # D5: a score or study duration is not a calibrated mastery delta.
        "mastery_changes": [], "concepts_lit": concepts_lit,
        "tasks_done": done, "tasks_total": total,
        "has_activity": bool(metrics["finished_count"] or reviews["done"] or evaluations or quizzes or has_activity_event),
        "due_reviews": await count_due_reviews(db, user_id, now),
        "tomorrow_reviews": tomorrow_reviews, "goal_changes": goal_changes[:1], "streak": streak,
        "tomorrow_task": {"id": next_task.id, "title": next_task.title} if next_task else None,
        "completion_ready": bool(total and total == done and await completion_event(db, user_id, local_day)),
        "truncated": truncated or history_truncated,
    }
