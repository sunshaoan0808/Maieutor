"""Coach D1 plan proposals: source-bound, user-approved multi-option planning.

A model can suggest plans, never create a Goal or Task. Persist the entire
dated option list; only a user-initiated hash-bound confirm mutates domains.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatActionDraft
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User
from app.services.learning_event_service import record_learning_event
from app.services.study_plan_builder import PlanBuildError, PlanParams, build_schedule, summarize_schedule
from app.services.user_today import user_today
from app.utils.utc import utc_now_db


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _when(value: Any, today: date, *, field: str = "日期") -> date:
    try:
        chosen = date.fromisoformat(str(value))
    except (TypeError, ValueError) as exc:
        raise _invalid(field + "格式无效") from exc
    if chosen < today:
        raise _invalid(field + "不能早于今天")
    return chosen


def _snapshot(material: Material | None, chapters: list[Chapter]):
    from app.services.study_plan_proposals import _content_revision, chapter_snapshot
    return ((_content_revision(material), chapter_snapshot(chapters))
            if material is not None else (None, None))


def _task_preview(tasks: list[dict]) -> dict:
    if not tasks:
        raise _invalid("学习方案需要至少一个任务")
    dates = [str(task["planned_date"]) for task in tasks]
    return {
        "tasks": tasks,
        "sessions": len(set(dates)),
        "finish_date": max(dates),
        "minutes_per_session": None,
        "deadline": None,
        "warnings": [],
    }


def _chapter_preview(option: dict, chapters: list[Chapter], today: date, locale: str,
                     adjustments: dict | None = None) -> tuple[dict, dict]:
    args = option.get("params") or {}
    changes = adjustments or {}
    try:
        start = _when(changes.get("start_date") or args.get("start_date"), today, field="开始日期")
        weekdays = changes.get("weekdays", args.get("weekdays"))
        per_session = changes.get("per_session", args.get("per_session"))
        chapter_ids = changes.get("chapter_ids", args.get("chapter_ids"))
        deadline_raw = changes.get("deadline", args.get("deadline"))
        deadline = _when(deadline_raw, today, field="截止日期") if deadline_raw else None
        if not isinstance(chapter_ids, list) or not chapter_ids or any(
            type(cid) is not int for cid in chapter_ids
        ):
            raise _invalid("请选择真实的学习章节")
        if (not isinstance(weekdays, list) or not weekdays
                or any(type(day) is not int for day in weekdays)
                or type(per_session) is not int):
            raise _invalid("学习日期或单次章节数无效")
        if not set(chapter_ids).issubset({ch.id for ch in chapters}):
            raise _invalid("所选章节不属于资料")
        params = PlanParams(weekdays, per_session, start, chapter_ids, deadline)
        plan = build_schedule(chapters, params, locale=locale)
        preview = summarize_schedule(plan, deadline)
    except (PlanBuildError, TypeError, ValueError) as exc:
        raise _invalid(str(exc)) from exc
    return {
        "weekdays": list(params.weekdays), "per_session": int(params.per_session),
        "start_date": params.start_date.isoformat(), "chapter_ids": list(params.chapter_ids),
        "deadline": params.deadline.isoformat() if params.deadline else None,
    }, preview


def _custom_preview(option: dict, today: date) -> dict:
    tasks = option.get("tasks")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 30:
        raise _invalid("自定义方案需要 1–30 个任务")
    result: list[dict] = []
    seen_slots: set[tuple[str, str, str]] = set()
    for entry in tasks:
        if not isinstance(entry, dict):
            raise _invalid("任务格式无效")
        title = str(entry.get("title") or "").strip()
        kind = str(entry.get("task_type") or "learn")
        if not title or len(title) > 120 or kind not in {
            "learn", "practice", "review", "summarize"
        }:
            raise _invalid("任务类型或标题无效")
        if entry.get("planned_date") is None:
            raise _invalid("自定义任务必须指定日期")
        when = _when(entry.get("planned_date"), today, field="任务日期")
        slot = (title, kind, when.isoformat())
        if slot in seen_slots:
            raise _invalid("自定义方案中不能重复添加相同任务")
        seen_slots.add(slot)
        result.append({
            "title": title, "description": str(entry.get("description") or "")[:1000],
            "task_type": kind, "planned_date": when.isoformat(),
            "chapter_id": None, "minutes": None,
        })
    return _task_preview(result)


async def create_coach_plan_proposal(
    db: AsyncSession, user_id: int, conversation_id: int, turn_id: str,
    tool_call_id: str, args: dict,
) -> dict:
    """Call AFTER owning-conversation check and user mutation lock."""
    from app.services.study_plan_proposals import PlanConflict
    previous = await db.scalar(select(StudyPlanProposal).where(
        StudyPlanProposal.user_id == user_id,
        StudyPlanProposal.conversation_id == conversation_id,
        StudyPlanProposal.turn_id == turn_id,
        StudyPlanProposal.tool_call_id == tool_call_id[:100],
    ))
    if previous:
        return _model_receipt(previous)

    options = args.get("options") or []
    if not options or len(options) > 3:
        raise _invalid("请选择 1–3 个可比较的学习方案")
    keys = [option["key"] for option in options]
    if len(keys) != len(set(keys)) or args.get("recommended_key") not in keys:
        raise _invalid("方案选项编号或推荐选项无效")
    material_id = args.get("material_id")
    goal_id = args.get("existing_goal_id")
    goal = None
    if goal_id:
        goal = await db.scalar(select(Goal).where(
            Goal.id == goal_id, Goal.user_id == user_id, Goal.status == "active",
        ))
        if goal is None:
            raise HTTPException(404, "学习目标不存在")
        if material_id and goal.material_id != material_id:
            raise _invalid("目标和资料关联不一致")
        material_id = goal.material_id
    material = None
    chapters: list[Chapter] = []
    if material_id is not None:
        material = await db.scalar(select(Material).where(
            Material.id == material_id, Material.user_id == user_id,
        ))
        if material is None:
            raise HTTPException(404, "资料不存在")
        chapters = (await db.scalars(select(Chapter).where(
            Chapter.material_id == material_id,
        ).order_by(Chapter.order_index, Chapter.id))).all()
        if goal is None:
            goal = await db.scalar(select(Goal).where(
                Goal.material_id == material_id, Goal.user_id == user_id,
                Goal.status == "active",
            ).order_by(Goal.id.desc()))
    if any(option["kind"] == "chapter_schedule" for option in options) and material is None:
        raise _invalid("按章节规划需要绑定自己的资料")

    today = await user_today(db, user_id)
    locale = await db.scalar(select(User.locale).where(User.id == user_id)) or "zh-CN"
    existing = set()
    if goal:
        existing = set((await db.scalars(select(Task.chapter_id).where(
            Task.goal_id == goal.id, Task.chapter_id.is_not(None),
        ))).all())
    unplanned = [ch for ch in chapters if ch.id not in existing]
    available_ids = {ch.id for ch in unplanned}
    built = []
    for option in options:
        kind = option["kind"]
        if kind == "chapter_schedule":
            chapter_ids = (option["chapter_ids"] if option.get("chapter_ids") is not None
                           else [ch.id for ch in unplanned])
            if len(set(chapter_ids)) != len(chapter_ids) or not set(chapter_ids).issubset(available_ids):
                raise _invalid("不能为已安排或不属于该资料的章节生成新学习任务")
            params, preview = _chapter_preview({
                "params": {
                    "weekdays": ([0, 1, 2, 3, 4] if option.get("weekdays") is None
                                 else option["weekdays"]),
                    "per_session": (1 if option.get("per_session") is None
                                    else option["per_session"]),
                    "start_date": (today.isoformat() if option.get("start_date") is None
                                   else option["start_date"]),
                    "chapter_ids": chapter_ids, "deadline": None,
                },
            }, chapters, today, locale)
            original_tasks = None
        else:
            if option.get("tasks") is None:
                raise _invalid("自定义方案没有任务列表")
            if len(option["tasks"]) > 30:
                raise _invalid("自定义任务最多 30 个")
            preview = _custom_preview(option, today)
            params = None
            original_tasks = preview["tasks"]
        built.append({
            "key": option["key"], "label": option["label"],
            "summary": option["summary"], "kind": kind,
            "recommended": option["key"] == args["recommended_key"],
            "params": params, "tasks": original_tasks,
            "preview": preview,
        })
    content_revision, chapter_revision = _snapshot(material, chapters)
    target_title = str(args["goal_title"]).strip()
    prior = (await db.scalars(select(StudyPlanProposal).where(
        StudyPlanProposal.user_id == user_id,
        StudyPlanProposal.source == "coach",
        StudyPlanProposal.conversation_id == conversation_id,
        StudyPlanProposal.status == "pending",
    ))).all()
    for older in prior:
        if (material_id is not None and older.material_id == material_id) or (
            material_id is None and older.material_id is None
            and (older.payload or {}).get("goal_title") == target_title
        ):
            older.status = "superseded"
    row = StudyPlanProposal(
        user_id=user_id, source="coach",
        conversation_id=conversation_id, turn_id=str(turn_id)[:100],
        tool_call_id=tool_call_id[:100],
        material_id=material_id, goal_id=goal.id if goal else None,
        status="pending", revision=1,
        payload={
            "material_title": material.title if material else target_title,
            "goal_title": target_title, "goal_description": args.get("goal_description") or "",
            "existing_goal_title": goal.title if goal else None,
            "recommended_key": args["recommended_key"], "options": built,
            "chapters": [{
                "id": int(ch.id), "title": ch.title,
                "estimate": None, "confidence": None, "coverage": None,
            } for ch in unplanned],
        },
        material_content_hash=content_revision,
        outline_revision=chapter_revision,
        goal_sync_version=goal.sync_version if goal else None,
        created_at=utc_now_db(),
        expires_at=utc_now_db() + timedelta(days=7),
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return _model_receipt(row)


def _model_receipt(row: StudyPlanProposal) -> dict:
    options = (row.payload or {}).get("options") or []
    return {
        "proposal_id": int(row.id),
        "status": "waiting_for_user" if row.status == "pending" else row.status,
        "options": [{
            "key": option["key"], "label": option["label"],
            "sessions": option["preview"]["sessions"],
            "finish_date": option["preview"]["finish_date"],
        } for option in options],
    }


async def _verified_coach_source(db: AsyncSession, user_id: int, row: StudyPlanProposal):
    """Reject content, outline, goal or chapter changes since proposal."""
    from app.services.study_plan_proposals import PlanConflict
    material = None
    chapters = []
    if row.material_id:
        material = await db.scalar(select(Material).where(
            Material.id == row.material_id, Material.user_id == user_id,
        ))
        if not material:
            raise PlanConflict("PROPOSAL_STALE", "资料已被删除")
        chapters = (await db.scalars(select(Chapter).where(
            Chapter.material_id == material.id,
        ).order_by(Chapter.order_index, Chapter.id))).all()
    content, revision = _snapshot(material, chapters)
    if (content != row.material_content_hash or revision != row.outline_revision):
        raise PlanConflict("PROPOSAL_STALE", "原始资料或章节已经变化")
    goal = None
    if row.goal_id:
        goal = await db.scalar(select(Goal).where(
            Goal.id == row.goal_id, Goal.user_id == user_id, Goal.status == "active",
        ))
        if (not goal or goal.material_id != row.material_id
                or goal.sync_version != row.goal_sync_version):
            raise PlanConflict("PROPOSAL_STALE", "目标已被其他操作修改")
    elif material is not None:
        other = await db.scalar(select(Goal.id).where(
            Goal.user_id == user_id, Goal.material_id == material.id,
            Goal.status == "active",
        ))
        if other:
            raise PlanConflict("PROPOSAL_STALE", "已有新的学习目标，请重新生成方案")
    return material, chapters, goal


def _verified_option(row: StudyPlanProposal, key: str):
    return next((opt for opt in row.payload["options"] if opt["key"] == key), None)


def _resolved_coach_preview(row: StudyPlanProposal, chosen: dict,
                            chapters: list[Chapter], today: date, locale: str,
                            changes: dict) -> tuple[dict, dict]:
    from app.services.study_plan_proposals import PlanConflict
    kind = chosen["kind"]
    title = changes.get("goal_title", row.payload["goal_title"])
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
        raise _invalid("目标名称无效")
    title = title.strip()
    if kind == "custom_tasks":
        if set(changes) - {"goal_title"}:
            raise _invalid("自定义任务方案只支持修改目标名称")
        # Do not regenerate model-authored data from client input. A draft
        # spanning midnight must never create retroactive overdue tasks.
        preview = _task_preview(chosen["tasks"])
        if any(date.fromisoformat(item["planned_date"]) < today
               for item in preview["tasks"]):
            raise PlanConflict("PROPOSAL_STALE", "原任务日期已过去，请重新制定方案")
        return {"option_key": chosen["key"], "goal_title": title}, preview
    allowed = {"weekdays", "per_session", "start_date",
               "chapter_ids", "deadline", "goal_title"}
    if set(changes) - allowed:
        raise _invalid("不支持的方案修改字段")
    params, preview = _chapter_preview(chosen, chapters, today, locale, changes)
    available = {int(item["id"]) for item in row.payload.get("chapters", [])}
    if not set(params["chapter_ids"]).issubset(available):
        raise PlanConflict("PROPOSAL_STALE", "章节已被安排或已改变")
    return {"option_key": chosen["key"], "goal_title": title, "params": params}, preview


async def preview_coach_plan(
    db: AsyncSession, user_id: int, row: StudyPlanProposal,
    option_key: str, adjustments: dict, revision: int,
) -> dict:
    from app.services.study_plan_proposals import PlanConflict, _hash
    if not isinstance(adjustments, dict):
        raise _invalid("方案调整内容无效")
    if revision != row.revision:
        raise PlanConflict("PROPOSAL_REVISION_CHANGED", "方案预览已经更新")
    material, chapters, _ = await _verified_coach_source(db, user_id, row)
    selected = _verified_option(row, option_key)
    if selected is None:
        raise _invalid("请选择有效的学习方案")
    today = await user_today(db, user_id)
    locale = await db.scalar(select(User.locale).where(User.id == user_id)) or "zh-CN"
    decision, preview = _resolved_coach_preview(
        row, selected, chapters, today, locale, adjustments,
    )
    digest = _hash({
        "proposal_id": row.id, "decision": decision, "preview": preview,
        "material_content_hash": row.material_content_hash,
        "outline_revision": row.outline_revision,
        "goal_sync_version": row.goal_sync_version,
    })
    row.revision += 1
    row.preview_hash = digest
    row.decision = {**decision, "preview": preview}
    await db.flush()
    return {
        "id": row.id, "status": row.status,
        "revision": row.revision, "preview_hash": digest,
        "decision": decision, **preview,
    }


async def confirm_coach_plan(
    db: AsyncSession, user_id: int, row: StudyPlanProposal,
) -> dict:
    """Must be called under the same user lock/transaction as confirm_plan."""
    from app.services.study_plan_proposals import PlanConflict, _hash
    material, chapters, goal = await _verified_coach_source(db, user_id, row)
    decision = (row.decision or {})
    option = _verified_option(row, decision.get("option_key"))
    if option is None:
        raise PlanConflict("PROPOSAL_PREVIEW_MISMATCH", "未找到最终选择的方案")
    today = await user_today(db, user_id)
    locale = await db.scalar(select(User.locale).where(User.id == user_id)) or "zh-CN"
    params = decision.get("params") or {}
    changes = {**params, "goal_title": decision.get("goal_title")}
    recomputed, preview = _resolved_coach_preview(
        row, option, chapters, today, locale, changes,
    )
    digest = _hash({
        "proposal_id": row.id, "decision": recomputed, "preview": preview,
        "material_content_hash": row.material_content_hash,
        "outline_revision": row.outline_revision,
        "goal_sync_version": row.goal_sync_version,
    })
    if digest != row.preview_hash or preview != decision.get("preview"):
        raise PlanConflict("PROPOSAL_PREVIEW_MISMATCH", "最终任务和已确认预览不一致")

    # Check exact selected task slots again while holding the mutation lock.
    if goal:
        prior = (await db.scalars(select(Task).where(Task.goal_id == goal.id))).all()
        chapters_used = {task.chapter_id for task in prior if task.chapter_id}
        occupied = {
            (task.title, task.task_type, task.planned_date)
            for task in prior
        }
        for item in preview["tasks"]:
            if (item.get("chapter_id") in chapters_used and item.get("chapter_id") is not None):
                raise PlanConflict("PROPOSAL_STALE", "章节已有其他学习任务")
            if (item["title"], item["task_type"], date.fromisoformat(item["planned_date"])) in occupied:
                raise PlanConflict("PROPOSAL_STALE", "该任务已经存在")
    else:
        goal = Goal(
            user_id=user_id, material_id=material.id if material else None,
            title=decision["goal_title"],
            description=row.payload.get("goal_description") or "用户确认的教练学习方案",
            status="active", target_level="80%",
        )
        db.add(goal)
        await db.flush()
        await record_learning_event(
            db, user_id, "goal.created", source="plan_proposals",
            payload={"title": goal.title},
            material_id=goal.material_id, goal_id=int(goal.id),
            dedupe_key=f"goal.created:{goal.id}",
        )
    if goal.title != decision["goal_title"]:
        goal.title = decision["goal_title"]
        await record_learning_event(
            db, user_id, "goal.updated", source="plan_proposals",
            payload={"title": goal.title, "reason": "coach_plan_confirmed"},
            material_id=goal.material_id, goal_id=goal.id,
            dedupe_key=f"goal.updated:plan_proposal:{row.id}",
        )
    if option["kind"] == "chapter_schedule":
        goal.plan_weekdays = ",".join(str(day) for day in params["weekdays"])
        goal.plan_per_session = params["per_session"]
        goal.plan_start_date = date.fromisoformat(params["start_date"])
        goal.plan_study_days_per_week = len(params["weekdays"])
        goal.plan_total_days = preview["sessions"]

    created = []
    for entry in preview["tasks"]:
        task = Task(
            goal_id=goal.id, title=entry["title"],
            description=entry.get("description"),
            chapter_id=entry.get("chapter_id"),
            task_type=entry["task_type"],
            planned_date=date.fromisoformat(entry["planned_date"]),
            status="pending",
        )
        db.add(task)
        await db.flush()
        await record_learning_event(
            db, user_id, "task.created", source="plan_proposals",
            payload={"title": task.title,
                     "planned_date": task.planned_date.isoformat()},
            material_id=goal.material_id, goal_id=int(goal.id),
            chapter_id=task.chapter_id, task_id=task.id,
            dedupe_key=f"task.created:{task.id}",
        )
        created.append({
            "id": task.id, "goal_id": goal.id, "title": task.title,
            "description": task.description,
            "chapter_id": task.chapter_id, "task_type": task.task_type,
            "planned_date": task.planned_date.isoformat(), "status": task.status,
        })
    result = {
        "status": "confirmed", "proposal_id": row.id,
        "goal": {"id": goal.id, "title": goal.title,
                 "material_id": goal.material_id, "status": goal.status},
        "goal_id": goal.id,
        "tasks": created, "task_ids": [task["id"] for task in created],
        "first_task": min(created, key=lambda task: task["planned_date"]) if created else None,
    }
    row.status = "confirmed"
    row.result = result
    row.decided_at = utc_now_db()
    # All older cards for the same material or conversation subject are stale.
    others = (await db.scalars(select(StudyPlanProposal).where(
        StudyPlanProposal.user_id == user_id,
        StudyPlanProposal.status == "pending",
        StudyPlanProposal.id != row.id,
    ))).all()
    for other in others:
        if (row.material_id and other.material_id == row.material_id) or (
            row.material_id is None and other.source == "coach"
            and other.conversation_id == row.conversation_id
            and other.material_id is None
            and other.payload.get("goal_title") == row.payload.get("goal_title")
        ):
            other.status = "superseded"
    draft = await db.scalar(select(ChatActionDraft).where(
        ChatActionDraft.user_id == user_id,
        ChatActionDraft.conversation_id == row.conversation_id,
        ChatActionDraft.turn_id == row.turn_id,
        ChatActionDraft.tool_call_id == row.tool_call_id,
    ))
    if draft:
        draft.status = "confirmed"
        draft.result_ref = json.dumps({
            "proposal_id": row.id, "status": "confirmed",
            "goal_id": goal.id, "task_ids": result["task_ids"],
        }, ensure_ascii=False)
        draft.decided_at = utc_now_db()
    await db.flush()
    return result
