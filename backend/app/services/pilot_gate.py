"""Shared soldering-pilot acceptance gate helpers.

The pilot is opt-in for goals whose confirmed roadmap is ``solder_reliability``
(or whose title clearly maps to that direction). Legacy/imported lesson tasks
often have no ``roadmap_node_key``, so the gate must not depend only on the node
key; otherwise those tasks would still bypass the 80-point acceptance check.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.progress import OutputEvaluation
from app.services.learning_roadmap_templates import direction_for_goal

PILOT_NODE_PREFIX = "solder-"


async def pilot_goal_ids(
    db: AsyncSession, user_id: int, goal_ids: list[int] | set[int],
) -> set[int]:
    """Return the subset of owned goals that belong to the solder pilot."""
    ids = {int(gid) for gid in goal_ids}
    if not ids:
        return set()
    goals = (await db.scalars(select(Goal).where(
        Goal.id.in_(ids), Goal.user_id == user_id,
    ))).all()
    matched = {
        int(goal.id) for goal in goals
        if direction_for_goal(goal.title or "") == "solder_reliability"
    }
    remaining = ids - matched
    if remaining:
        active_ids = (await db.scalars(select(LearningRoadmapVersion.goal_id).where(
            LearningRoadmapVersion.user_id == user_id,
            LearningRoadmapVersion.goal_id.in_(remaining),
            LearningRoadmapVersion.status == "active",
            LearningRoadmapVersion.direction_key == "solder_reliability",
        ))).all()
        matched.update(int(gid) for gid in active_ids)
    return matched


async def is_pilot_task(db: AsyncSession, task: Task) -> bool:
    if (task.roadmap_node_key or "").startswith(PILOT_NODE_PREFIX):
        return True
    # Match the task's goal owner-scoped; the caller already verified ownership.
    goal = await db.scalar(select(Goal).where(Goal.id == task.goal_id))
    if goal is None:
        return False
    return bool(await pilot_goal_ids(db, int(goal.user_id), [int(goal.id)]))


async def task_has_passed_evaluation(
    db: AsyncSession, user_id: int, task_id: int,
) -> bool:
    row = await db.scalar(select(OutputEvaluation.id).where(
        OutputEvaluation.user_id == user_id,
        OutputEvaluation.task_id == task_id,
        OutputEvaluation.passed.is_(True),
    ).limit(1))
    return row is not None
