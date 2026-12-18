"""One transactional task-completion boundary for every learning entrypoint.

Completion emits exactly one canonical task event per logical completion,
schedules its chapter review for TOMORROW (never on an unread GET), and
returns local-day task progress. Callers own the surrounding DB transaction.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.services.learning_event_service import record_learning_event
from app.services.pilot_gate import is_pilot_task, task_has_passed_evaluation
from app.services.review_schedule_identity import ensure_review_schedule
from app.services.user_today import user_today
from app.utils.sync import flush_sync_mutation
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db


@dataclass
class TaskCompletion:
    task: Task
    newly_completed: bool
    day_done: int
    day_total: int
    day_all_done_now: bool


async def complete_task(
    db: AsyncSession,
    user_id: int,
    task: Task,
    *,
    source: str,
    completed_at: datetime | None = None,
) -> TaskCompletion:
    """Mark one owned task as done, idempotently, with review+event in the caller transaction."""
    user_id = int(user_id)
    # Serialize different last-task completions too: both must not observe the
    # other task as pending and lose the day's completion transition.
    await lock_user_mutation(db, user_id)
    # Validate on every call: evaluated tasks and open sessions must never
    # be able to complete a cross-account task.
    owned = await db.scalar(select(Goal.id).where(
        Goal.id == task.goal_id, Goal.user_id == user_id))
    if owned is None:
        raise ValueError("task does not belong to this user")
    # Callers may have read the task before waiting for the user lock.
    await db.refresh(task, attribute_names=["status", "completed_at"])

    moment = completed_at or utc_now_db()
    newly_completed = task.status != "completed"
    if newly_completed and await is_pilot_task(db, task):
        if not await task_has_passed_evaluation(db, user_id, int(task.id)):
            raise HTTPException(
                status_code=409,
                detail="试点任务需先通过 80 分验收，不能直接完成",
            )
    if newly_completed:
        task.status = "completed"
        task.completed_at = moment
        await flush_sync_mutation(db)
        await record_learning_event(
            db, user_id, "task.completed", source=source,
            payload={
                "title": task.title,
                "planned_date": task.planned_date.isoformat() if task.planned_date else None,
            },
            goal_id=int(task.goal_id), task_id=int(task.id),
            chapter_id=int(task.chapter_id) if task.chapter_id else None,
            dedupe_key=f"task.completed:{task.id}:{moment.date().isoformat()}", occurred_at=moment,
        )
        if task.chapter_id is not None:
            await ensure_review_schedule(
                db, user_id=user_id, item_type="chapter", item_id=int(task.chapter_id),
                scheduled_date=moment + timedelta(days=1),
                interval_days=1, ease_factor=250, repetitions=0, status="pending",
            )

    day = await user_today(db, user_id, now=moment)
    counts = await db.execute(
        select(
            func.count(Task.id),
            func.count(Task.id).filter(Task.status == "completed"),
        ).join(Goal, Goal.id == Task.goal_id).where(
            Goal.user_id == user_id,
            Task.planned_date == day,
        )
    )
    total, done = counts.one()
    all_done_now = bool(newly_completed and task.planned_date == day and total and total == done)
    if all_done_now:
        await record_learning_event(
            db, user_id, "day.tasks_all_completed", source=source,
            payload={"local_day": day.isoformat(), "tasks_done": int(done), "tasks_total": int(total)},
            dedupe_key=f"day.tasks_all_completed:{day.isoformat()}", occurred_at=moment,
        )
    return TaskCompletion(
        task=task,
        newly_completed=newly_completed,
        day_done=int(done or 0),
        day_total=int(total or 0),
        day_all_done_now=all_done_now,
    )
