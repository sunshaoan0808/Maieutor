"""Preview-before-write gate for Progress Engine bulk task proposals and replans.

The Progress Engine never writes Goals/Tasks when preparing a suggestion.
Only an explicit, version-bound PlanProposal confirmation can mutate them.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User
from app.services.learning_event_service import record_learning_event
from app.services.user_today import user_today
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db

SOURCES = frozenset({"training_tasks", "seven_day", "adaptive_replan"})
BATCH_SOURCES = frozenset({"training_tasks", "seven_day"})


def _plan_payload(
    material: Material, goal: Goal | None, source: str,
    tasks: list[dict[str, Any]], locale: str,
) -> dict:
    labels = {
        "training_tasks": ("训练任务", "按需要的题型安排训练"),
        "seven_day": ("7 天学习计划", "按建议章节排出学习任务"),
        "adaptive_replan": ("自适应重排", "检查每项任务的旧日期与新日期"),
    } if locale != "en-US" else {
        "training_tasks": ("Practice tasks", "Practice the question types that need work"),
        "seven_day": ("7-day study plan", "Schedule the recommended chapters"),
        "adaptive_replan": ("Adaptive rescheduling", "Compare old and new task dates"),
    }
    title, summary = labels[source]
    return {
        "material_title": material.title,
        "goal_title": (goal.title if goal else (
            ("Study: " if locale == "en-US" else "学习目标：") + material.title
        )),
        "existing_goal_title": goal.title if goal else None,
        "recommended_key": "proposed",
        "chapters": [],
        "options": [{
            "key": "proposed", "label": title, "summary": summary,
            "recommended": True,
            "kind": "reschedule" if source == "adaptive_replan" else "custom_tasks",
            "preview": _preview_tasks(tasks),
            "params": None,
        }],
    }


def _preview_tasks(tasks: list[dict]) -> dict:
    dates = [str(task["planned_date"]) for task in tasks if task.get("planned_date")]
    return {
        "tasks": deepcopy(tasks),
        "sessions": len(set(dates)),
        "finish_date": max(dates) if dates else None,
        "minutes_per_session": None,
        "deadline": None,
        "warnings": [],
    }


async def _pending_proposal(
    db: AsyncSession, user_id: int, material: Material,
    goal: Goal | None, source: str, tasks: list[dict],
) -> StudyPlanProposal:
    from app.services.study_plan_proposals import chapter_snapshot, _content_revision

    chapters = (await db.scalars(select(Chapter).where(
        Chapter.material_id == material.id,
    ).order_by(Chapter.order_index, Chapter.id))).all()
    # Mutating a source field or task selection invalidates old signed previews;
    # superseding is preferable to silently changing what the user saw.
    olds = (await db.scalars(select(StudyPlanProposal).where(
        StudyPlanProposal.user_id == user_id,
        StudyPlanProposal.material_id == material.id,
        StudyPlanProposal.source == source,
        StudyPlanProposal.status == "pending",
    ))).all()
    for old in olds:
        old.status = "superseded"
    locale = await db.scalar(select(User.locale).where(User.id == user_id)) or "zh-CN"
    proposal = StudyPlanProposal(
        user_id=user_id, source=source, material_id=material.id,
        goal_id=goal.id if goal else None,
        revision=1, status="pending",
        payload=_plan_payload(material, goal, source, tasks, locale),
        material_content_hash=_content_revision(material),
        outline_revision=chapter_snapshot(chapters),
        goal_sync_version=goal.sync_version if goal else None,
        created_at=utc_now_db(), expires_at=utc_now_db() + timedelta(days=7),
    )
    db.add(proposal)
    await db.flush()
    await db.refresh(proposal)
    return proposal


async def prepare_bulk_tasks(
    db: AsyncSession, user_id: int, material_id: int, source: str,
    desired: list[dict[str, Any]],
) -> dict:
    """Prepare 1..30 dated tasks, excluding already scheduled identical slots."""
    if source not in BATCH_SOURCES:
        raise ValueError("unsupported task proposal source")
    await lock_user_mutation(db, user_id)
    material = await db.scalar(select(Material).where(
        Material.id == material_id, Material.user_id == user_id,
    ))
    if material is None:
        raise HTTPException(404, "资料不存在")
    goal = await db.scalar(select(Goal).where(
        Goal.user_id == user_id, Goal.material_id == material_id,
        Goal.status == "active",
    ).order_by(Goal.id.desc()))
    existing: set[tuple] = set()
    if goal:
        rows = (await db.scalars(select(Task).where(Task.goal_id == goal.id))).all()
        existing = {(str(t.task_type), t.chapter_id, t.planned_date, t.title)
                    for t in rows}
    today = await user_today(db, user_id)
    proposed: list[dict] = []
    seen: set[tuple] = set()
    for item in desired:
        if not isinstance(item, dict):
            raise HTTPException(422, "任务方案格式无效")
        title = str(item.get("title") or "").strip()[:200]
        kind = str(item.get("task_type") or "").strip()
        if not title or kind not in {"learn", "practice", "review", "summarize"}:
            raise HTTPException(422, "任务方案格式无效")
        try:
            when = date.fromisoformat(str(item["planned_date"]))
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(422, "任务日期无效") from exc
        if when < today:
            raise HTTPException(422, "任务日期不能早于今天")
        cid = item.get("chapter_id")
        if cid is not None:
            chapter = await db.scalar(select(Chapter.id).where(
                Chapter.id == cid, Chapter.material_id == material_id,
            ))
            if not chapter:
                raise HTTPException(422, "任务章节不属于资料")
        key = (kind, cid, when, title)
        if key in existing or key in seen:
            continue
        seen.add(key)
        proposed.append({
            "title": title,
            "task_type": kind,
            "chapter_id": cid,
            "planned_date": when.isoformat(),
            "description": str(item.get("description") or "")[:1000],
            "minutes": None,
        })
    if not proposed:
        return {"material_id": material_id, "goal_id": goal.id if goal else None,
                "status": "nothing_to_add", "proposal": None, "created_task_count": 0}
    if len(proposed) > 30:
        raise HTTPException(422, "一次最多规划 30 个任务")
    proposal = await _pending_proposal(db, user_id, material, goal, source, proposed)
    return {"material_id": material_id, "goal_id": goal.id if goal else None,
            "status": "pending",
            "proposal": {"id": proposal.id, "status": proposal.status},
            "created_task_count": 0}


async def prepare_reschedule(
    db: AsyncSession, user_id: int, material_id: int, days: int, mode: str,
) -> dict:
    """Use existing priority rules but do not update any Task row."""
    await lock_user_mutation(db, user_id)
    material = await db.scalar(select(Material).where(
        Material.id == material_id, Material.user_id == user_id,
    ))
    if material is None:
        raise HTTPException(404, "资料不存在")
    goal = await db.scalar(select(Goal).where(
        Goal.material_id == material_id, Goal.user_id == user_id,
        Goal.status == "active",
    ).order_by(Goal.id.desc()))
    if goal is None:
        return {"material_id": material_id, "status": "no_tasks",
                "goal_id": None, "proposal": None, "rescheduled": 0}

    from app.models.question import Question, WrongQuestion
    chapters = (await db.scalars(select(Chapter).where(
        Chapter.material_id == material_id,
    ))).all()
    from app.services.chapter_mastery_service import get_chapter_masteries
    projections = await get_chapter_masteries(db, user_id, [ch.id for ch in chapters])
    chapter_levels = {cid: projection["estimate"] for cid, projection in projections.items()}
    questions = (await db.scalars(select(Question).where(
        Question.user_id == user_id, Question.chapter_id.in_(chapter_levels)
    ))).all() if chapter_levels else []
    by_question = {int(q.id): q for q in questions}
    wrongs = (await db.scalars(select(WrongQuestion).where(
        WrongQuestion.user_id == user_id,
        WrongQuestion.question_id.in_(by_question),
    ))).all() if by_question else []
    wrong_pressure: dict[int, int] = {}
    for entry in wrongs:
        q = by_question.get(entry.question_id)
        if q:
            wrong_pressure[q.chapter_id] = (
                wrong_pressure.get(q.chapter_id, 0) + int(entry.wrong_count or 1)
            )
    tasks = (await db.scalars(select(Task).where(
        Task.goal_id == goal.id, Task.status.in_(("pending", "in_progress")),
    ))).all()
    if not tasks:
        return {"material_id": material_id, "status": "no_tasks",
                "goal_id": goal.id, "proposal": None, "rescheduled": 0}

    def priority(task: Task) -> float:
        weight = {"review": 8, "practice": 10, "summarize": 6}.get(task.task_type, 0)
        score = 50 + weight
        cid = int(task.chapter_id) if task.chapter_id else None
        if cid is not None and cid in chapter_levels:
            if chapter_levels[cid] is not None:
                score += (100 - chapter_levels[cid]) * 0.35
            score += wrong_pressure.get(cid, 0) * 1.2
        if mode == "weak_first" and cid in chapter_levels and chapter_levels[cid] is not None and chapter_levels[cid] < 60:
            score += 12
        elif mode == "output_first" and task.task_type == "summarize":
            score += 12
        if task.status == "in_progress":
            score += 5
        return score

    today = await user_today(db, user_id)
    changes: list[dict] = []
    for idx, task in enumerate(sorted(tasks, key=lambda t: (-priority(t), t.id))[:days * 2]):
        new_day = today + timedelta(days=idx // 2)
        if task.planned_date == new_day:
            continue
        changes.append({
            "task_id": int(task.id),
            "title": task.title,
            "task_type": task.task_type,
            "chapter_id": task.chapter_id,
            "from_date": task.planned_date.isoformat() if task.planned_date else None,
            "planned_date": new_day.isoformat(),
            "sync_version": int(task.sync_version),
            "priority": round(priority(task), 1),
        })
    if not changes:
        return {"material_id": material_id, "status": "nothing_to_change",
                "goal_id": goal.id, "proposal": None, "rescheduled": 0}
    if len(changes) > 30:
        raise HTTPException(422, "一次最多重排 30 个任务")
    proposal = await _pending_proposal(db, user_id, material, goal,
                                       "adaptive_replan", changes)
    return {"material_id": material_id, "goal_id": goal.id,
            "status": "pending", "focus_mode": mode, "days": days,
            "proposal": {"id": proposal.id, "status": proposal.status},
            "rescheduled": 0}


async def preview_progress_plan(
    db: AsyncSession, user_id: int, row: StudyPlanProposal,
    option_key: str, adjustments: dict, revision: int,
) -> dict:
    from app.services.study_plan_proposals import (
        PlanConflict, _verified_source, _hash,
    )
    if not isinstance(adjustments, dict):
        raise HTTPException(422, "任务方案调整格式无效")
    allowed = {"goal_title"} if row.source in BATCH_SOURCES else set()
    if any(key not in allowed for key in adjustments):
        raise HTTPException(422, "这个方案只支持调整目标名称")
    if option_key != "proposed":
        raise HTTPException(422, "学习方案选项无效")
    await _verified_source(db, user_id, row)
    if row.revision != revision:
        raise PlanConflict("PROPOSAL_REVISION_CHANGED", "方案已经更新")
    title = str(adjustments.get("goal_title")
                or row.payload["goal_title"]).strip()
    if not 1 <= len(title) <= 120:
        raise HTTPException(422, "目标名称无效")
    preview = deepcopy(row.payload["options"][0]["preview"])
    if row.source in BATCH_SOURCES and preview["tasks"]:
        today = await user_today(db, user_id)
        if any(date.fromisoformat(task["planned_date"]) < today
               for task in preview["tasks"]):
            raise PlanConflict("PROPOSAL_STALE", "任务日期已过去，请重新生成方案")
    decision = {"option_key": "proposed", "goal_title": title}
    digest = _hash({
        "proposal_id": row.id,
        "decision": decision, "preview": preview,
        "material_content_hash": row.material_content_hash,
        "outline_revision": row.outline_revision,
        "goal_sync_version": row.goal_sync_version,
    })
    row.revision += 1
    row.preview_hash = digest
    row.decision = {**decision, "preview": preview}
    await db.flush()
    return {"id": row.id, "status": row.status,
            "revision": row.revision, "preview_hash": digest,
            "decision": decision, **preview}


async def confirm_progress_plan(
    db: AsyncSession, user_id: int, row: StudyPlanProposal,
    material: Material,
) -> dict:
    """Called under the existing user mutation lock after source validation."""
    from app.services.study_plan_proposals import PlanConflict, _hash
    decision = row.decision
    preview = deepcopy(row.payload["options"][0]["preview"])
    digest = _hash({
        "proposal_id": row.id,
        "decision": {"option_key": "proposed",
                     "goal_title": decision["goal_title"]},
        "preview": preview,
        "material_content_hash": row.material_content_hash,
        "outline_revision": row.outline_revision,
        "goal_sync_version": row.goal_sync_version,
    })
    if digest != row.preview_hash or preview != decision["preview"]:
        raise PlanConflict("PROPOSAL_PREVIEW_MISMATCH", "最新任务预览不一致")
    goal: Goal | None = None
    if row.goal_id:
        goal = await db.get(Goal, int(row.goal_id))
        if not goal or goal.user_id != user_id or goal.material_id != material.id:
            raise PlanConflict("PROPOSAL_STALE", "目标已失效")
    if row.source == "adaptive_replan" and goal is None:
        raise PlanConflict("PROPOSAL_STALE", "关联目标不存在")

    if row.source in BATCH_SOURCES:
        now = await user_today(db, user_id)
        if any(date.fromisoformat(task["planned_date"]) < now for task in preview["tasks"]):
            raise PlanConflict("PROPOSAL_STALE", "计划日期已过去")
        if goal is not None:
            prior = (await db.scalars(select(Task).where(Task.goal_id == goal.id))).all()
            slots = {(task.task_type, task.chapter_id, task.planned_date, task.title)
                     for task in prior}
            for item in preview["tasks"]:
                key = (item["task_type"], item.get("chapter_id"),
                       date.fromisoformat(item["planned_date"]), item["title"])
                if key in slots:
                    raise PlanConflict("PROPOSAL_STALE", "计划任务已有更新，请重新预览")
        if goal is None:
            goal = Goal(user_id=user_id, material_id=material.id,
                        title=decision["goal_title"], status="active",
                        description="根据确认的进度建议创建", target_level="80%")
            db.add(goal)
            await db.flush()
            await record_learning_event(
                db, user_id, "goal.created", source="plan_proposals",
                payload={"title": goal.title},
                material_id=material.id, goal_id=int(goal.id),
                dedupe_key=f"goal.created:{goal.id}",
            )
        elif goal.title != decision["goal_title"]:
            goal.title = decision["goal_title"]
            await record_learning_event(
                db, user_id, "goal.updated", source="plan_proposals",
                payload={"title": goal.title, "reason": "confirmed_progress_plan"},
                material_id=material.id, goal_id=int(goal.id),
                dedupe_key=f"goal.updated:plan_proposal:{row.id}",
            )
        created = []
        for entry in preview["tasks"]:
            task = Task(
                goal_id=int(goal.id), chapter_id=entry.get("chapter_id"),
                title=entry["title"], description=entry.get("description"),
                task_type=entry["task_type"], status="pending",
                planned_date=date.fromisoformat(entry["planned_date"]),
            )
            db.add(task)
            await db.flush()
            await record_learning_event(
                db, user_id, "task.created", source="plan_proposals",
                payload={"title": task.title,
                         "planned_date": task.planned_date.isoformat()},
                material_id=material.id, goal_id=int(goal.id),
                chapter_id=task.chapter_id, task_id=int(task.id),
                dedupe_key=f"task.created:{task.id}",
            )
            created.append({
                "id": task.id, "goal_id": goal.id, "title": task.title,
                "task_type": task.task_type, "chapter_id": task.chapter_id,
                "planned_date": task.planned_date.isoformat(),
                "description": task.description, "status": task.status,
            })
        result = {
            "status": "confirmed", "proposal_id": row.id,
            "goal": {"id": goal.id, "title": goal.title,
                     "material_id": material.id, "status": goal.status},
            "goal_id": goal.id, "tasks": created,
            "task_ids": [task["id"] for task in created],
            "first_task": created[0] if created else None,
        }
    else:
        assert goal is not None
        task_ids = [int(item["task_id"]) for item in preview["tasks"]]
        db_tasks = (await db.scalars(select(Task).where(
            Task.id.in_(task_ids), Task.goal_id == goal.id,
        ))).all()
        by_id = {int(task.id): task for task in db_tasks}
        changed = []
        skipped = []
        for item in preview["tasks"]:
            task = by_id.get(int(item["task_id"]))
            if not task or task.status not in ("pending", "in_progress") or (
                int(task.sync_version) != int(item["sync_version"])
            ) or (task.planned_date.isoformat() if task.planned_date else None) != item.get("from_date"):
                skipped.append({"task_id": item["task_id"],
                                "title": item["title"], "reason": "changed"})
                continue
            task.planned_date = date.fromisoformat(item["planned_date"])
            await db.flush()
            await record_learning_event(
                db, user_id, "task.updated", source="plan_proposals",
                payload={"title": task.title,
                         "from_date": item["from_date"],
                         "planned_date": item["planned_date"]},
                material_id=material.id, goal_id=goal.id, task_id=task.id,
                chapter_id=task.chapter_id,
                dedupe_key=f"task.updated:plan_proposal:{row.id}:{task.id}",
            )
            changed.append({"task_id": task.id, "title": task.title,
                            "from_date": item["from_date"],
                            "planned_date": item["planned_date"]})
        result = {
            "status": "confirmed", "proposal_id": row.id,
            "goal": {"id": goal.id, "title": goal.title,
                     "material_id": material.id, "status": goal.status},
            "goal_id": goal.id, "tasks": [],
            "task_ids": [], "first_task": None,
            "rescheduled": len(changed), "changed": changed,
            "skipped": skipped,
        }

    row.status = "confirmed"
    row.result = result
    row.decided_at = utc_now_db()
    others = (await db.scalars(select(StudyPlanProposal).where(
        StudyPlanProposal.user_id == user_id,
        StudyPlanProposal.material_id == material.id,
        StudyPlanProposal.status == "pending",
        StudyPlanProposal.id != row.id,
    ))).all()
    for other in others:
        other.status = "superseded"
    await db.flush()
    return result
