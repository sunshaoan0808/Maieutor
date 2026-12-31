"""Course-first aggregation: courses list and the single next action."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.session import StudySession
from app.models.user import User
from app.routers.goals import load_daily_task_rows
from app.schemas.course import (
    CourseChapter,
    CourseItem,
    CourseNextChapter,
    CourseProgress,
    CoursesResponse,
    NextActionResponse,
)
from app.services.course_outcomes import generate_and_store_course_outcomes
from app.services.curriculum_quality import audit_curriculum
from app.services.curriculum_repair import repair_material_curriculum
from app.services.review_due_count import count_due_reviews
from app.services.today_primary_action_service import resolve_today_primary_action
from app.services.user_today import user_today
from app.utils.utc import utc_now_db

router = APIRouter()

ACTIVE_COURSE_STATUSES = ("active", "paused")


def estimate_minutes(chapter: Chapter) -> int:
    """Estimate a session from chapter length: ~220 chars per minute, 10–45."""
    length = len((chapter.content or "").strip())
    if length <= 0:
        return 25
    return max(10, min(45, round(length / 220)))


def _chapter_ref(chapter: Chapter) -> CourseChapter:
    return CourseChapter(id=chapter.id, title=chapter.title, page_start=None)


async def _primary_goal_id(
    db: AsyncSession,
    user_id: int,
    goals: list[Goal],
) -> Optional[int]:
    """Most recent active-goal study activity, falling back to the first course."""
    active_ids = [int(g.id) for g in goals if g.status == "active"]
    if not active_ids:
        return int(goals[0].id)

    latest_event = (await db.execute(
        select(LearningEvent.goal_id, LearningEvent.timestamp)
        .where(
            LearningEvent.user_id == user_id,
            LearningEvent.goal_id.in_(active_ids),
        )
        .order_by(LearningEvent.timestamp.desc(), LearningEvent.id.desc())
        .limit(1)
    )).first()

    session_activity = func.coalesce(
        StudySession.last_active_at,
        StudySession.started_at,
        StudySession.created_at,
    )
    latest_session = (await db.execute(
        select(Goal.id, session_activity.label("activity_at"))
        .join(Material, Goal.material_id == Material.id)
        .join(Chapter, Chapter.material_id == Material.id)
        .join(StudySession, StudySession.chapter_id == Chapter.id)
        .where(
            StudySession.user_id == user_id,
            Goal.id.in_(active_ids),
        )
        .order_by(session_activity.desc())
        .limit(1)
    )).first()

    candidates: list[tuple[datetime, int]] = []
    if latest_event and latest_event[0] in active_ids and latest_event[1] is not None:
        candidates.append((latest_event[1], int(latest_event[0])))
    if latest_session and latest_session[0] in active_ids and latest_session[1] is not None:
        candidates.append((latest_session[1], int(latest_session[0])))
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]
    return active_ids[0]


async def _course_snapshot(db: AsyncSession, user_id: int) -> dict:
    goals = list((await db.execute(
        select(Goal)
        .where(
            Goal.user_id == user_id,
            Goal.status.in_(ACTIVE_COURSE_STATUSES),
        )
        .order_by(
            case((Goal.status == "active", 0), else_=1),
            Goal.deadline.is_(None),
            Goal.deadline.asc(),
            Goal.updated_at.desc(),
            Goal.id.asc(),
        )
    )).scalars().all())
    if not goals:
        return {"courses": [], "primary_goal_id": None}

    material_ids = {int(g.material_id) for g in goals if g.material_id}
    material_titles: dict[int, str] = {}
    if material_ids:
        material_titles = {
            int(mid): title
            for mid, title in (await db.execute(
                select(Material.id, Material.title).where(
                    Material.id.in_(material_ids),
                    Material.user_id == user_id,
                )
            )).all()
        }

    chapters_by_material: dict[int, list[Chapter]] = defaultdict(list)
    if material_titles:
        for chapter in (await db.execute(
            select(Chapter)
            .where(Chapter.material_id.in_(list(material_titles.keys())))
            .order_by(Chapter.material_id.asc(), Chapter.order_index.asc(), Chapter.id.asc())
        )).scalars().all():
            chapters_by_material[int(chapter.material_id)].append(chapter)

    goal_ids = [int(g.id) for g in goals]
    completed_chapters: dict[int, set[int]] = defaultdict(set)
    for goal_id, chapter_id in (await db.execute(
        select(Task.goal_id, Task.chapter_id).where(
            Task.goal_id.in_(goal_ids),
            Task.status == "completed",
            Task.chapter_id.isnot(None),
        )
    )).all():
        completed_chapters[int(goal_id)].add(int(chapter_id))

    today = await user_today(db, user_id)
    daily_rows = await load_daily_task_rows(
        db,
        user_id=user_id,
        day=today,
        max_roadmap=None,
    )
    pending_by_goal: dict[int, int] = defaultdict(int)
    for task, _material_id in daily_rows:
        if task.status != "completed":
            pending_by_goal[int(task.goal_id)] += 1

    courses: list[dict] = []
    for goal in goals:
        material_id = int(goal.material_id) if goal.material_id else None
        material_title = material_titles.get(material_id) if material_id else None
        ordered = chapters_by_material.get(material_id, []) if material_id else []
        positions = {int(chapter.id): index for index, chapter in enumerate(ordered)}

        current_chapter = None
        current_id = int(goal.plan_current_chapter_id) if goal.plan_current_chapter_id else None
        if current_id is not None:
            current_chapter = next((c for c in ordered if int(c.id) == current_id), None)

        total = len(ordered)
        is_completed = (goal.status or "") == "completed"
        # done = 已完成章数。plan_current 指向"正在学/下一章"，所以它前面的章节才算完成；
        # 早先用 index+1 会让新建课程就显示 1/16、学完第 1 章显示 2/16。
        done = (
            total
            if is_completed and total
            else (positions[int(current_chapter.id)] if current_chapter is not None else 0)
        )
        done = min(done, total)
        percent = round(done * 100 / total) if total else 0

        completed_for_goal = completed_chapters.get(int(goal.id), set())
        if is_completed:
            next_chapter = None
        else:
            next_chapter = current_chapter or next(
                (chapter for chapter in ordered if int(chapter.id) not in completed_for_goal),
                ordered[0] if ordered else None,
            )

        courses.append({
            "goal_id": int(goal.id),
            "title": goal.title,
            "material_id": material_id,
            "material_title": material_title,
            "status": goal.status,
            "progress": {"done": done, "total": total, "percent": percent},
            "current_chapter": _chapter_ref(current_chapter).model_dump() if current_chapter else None,
            "next_chapter": (
                CourseNextChapter(
                    id=next_chapter.id,
                    title=next_chapter.title,
                    page_start=None,
                    est_minutes=estimate_minutes(next_chapter),
                ).model_dump()
                if next_chapter else None
            ),
            "today_task_count": pending_by_goal.get(int(goal.id), 0),
            "deadline": goal.deadline,
        })

    return {
        "courses": courses,
        "primary_goal_id": await _primary_goal_id(db, user_id, goals),
    }


@router.get("/courses", response_model=CoursesResponse)
async def list_courses(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    snapshot = await _course_snapshot(db, int(current_user.id))
    return CoursesResponse(courses=[CourseItem(**course) for course in snapshot["courses"]],
                           primary_goal_id=snapshot["primary_goal_id"])


@router.get("/courses/{goal_id}/health")
async def get_course_health(
    goal_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """课程体检：结构、正文大小、串章、课时包覆盖和课程目标。"""
    goal = await db.scalar(
        select(Goal).where(Goal.id == goal_id, Goal.user_id == int(current_user.id))
    )
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程不存在")
    if goal.material_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="课程还没有关联资料")
    material = await db.scalar(
        select(Material).where(Material.id == int(goal.material_id), Material.user_id == int(current_user.id))
    )
    if material is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程资料不存在")
    chapters = list((await db.execute(
        select(Chapter)
        .where(Chapter.material_id == material.id)
        .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
    )).scalars().all())
    report = audit_curriculum(material, chapters)
    outcomes = goal.course_outcomes if isinstance(goal.course_outcomes, list) else []
    report.update({
        "goal_id": int(goal.id),
        "material_id": int(material.id),
        "has_outcomes": bool(outcomes),
        "outcomes": outcomes,
        "repairable": report["status"] == "block" and bool(
            (material.content or "").strip()
            or any((chapter.content or "").strip() for chapter in chapters)
        ),
    })
    return report


@router.post("/courses/{goal_id}/curriculum/repair")
async def repair_course_curriculum(
    goal_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """一键整理课程：从资料原文重建 3000–6000 字顶层课时，保留旧章节 ID。"""
    goal = await db.scalar(
        select(Goal).where(Goal.id == goal_id, Goal.user_id == int(current_user.id))
    )
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程不存在")
    if goal.material_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="课程还没有关联资料")
    material = await db.scalar(
        select(Material).where(Material.id == int(goal.material_id), Material.user_id == int(current_user.id))
    )
    if material is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程资料不存在")
    chapters = list((await db.execute(
        select(Chapter)
        .where(Chapter.material_id == material.id)
        .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
    )).scalars().all())
    try:
        summary = await repair_material_curriculum(db, material, chapter_rows=chapters)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    outcomes_cleared = False
    if summary.get("changed"):
        # 重建后课时 ID/标题可能变化，旧目标需要按新结构重新生成。
        goals = (await db.execute(
            select(Goal).where(Goal.material_id == material.id, Goal.user_id == int(current_user.id))
        )).scalars().all()
        for row in goals:
            if row.course_outcomes:
                row.course_outcomes = None
                outcomes_cleared = True
        await db.commit()
    return {
        "goal_id": int(goal.id),
        "changed": bool(summary.get("changed")),
        "reason": summary.get("reason"),
        "before": summary.get("before"),
        "after": summary.get("after"),
        "lessons": summary.get("lessons"),
        "used_fallback": summary.get("used_fallback", False),
        "outcomes_cleared": outcomes_cleared,
    }


@router.post("/courses/{goal_id}/outcomes/generate")
async def generate_course_outcome_set(
    goal_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """生成 3–5 条课程级学习目标（可检验，并绑定对应课时）。"""
    user_id = int(current_user.id)
    goal = await db.scalar(select(Goal).where(Goal.id == goal_id, Goal.user_id == user_id))
    if goal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程不存在")
    if goal.material_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="课程还没有关联资料")
    material = await db.scalar(
        select(Material).where(Material.id == int(goal.material_id), Material.user_id == user_id)
    )
    if material is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="课程资料不存在")
    chapters = list((await db.execute(
        select(Chapter)
        .where(Chapter.material_id == material.id, Chapter.parent_id.is_(None))
        .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
    )).scalars().all())
    report = audit_curriculum(material, chapters)
    if any(issue["severity"] == "block" for issue in report["issues"]):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="课程结构还有问题（超长/串章/空章），请先点“整理课程结构”再生成目标",
        )
    lesson_chapters = [chapter for chapter in chapters if (chapter.content or "").strip()]
    if not lesson_chapters:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="课程没有可用课时")
    provider = None
    try:
        provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)
        language = getattr(current_user, "preferred_language", None) or "zh"
        outcomes = await generate_and_store_course_outcomes(
            db, goal, material, lesson_chapters, provider, language=language
        )
        await db.commit()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    finally:
        if provider is not None:
            await close_provider_safely(provider)
    return {"goal_id": int(goal.id), "outcomes": outcomes}


@router.get("/next-action", response_model=NextActionResponse)
async def get_next_action(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    resolved_primary = await resolve_today_primary_action(db, user_id)
    raw_primary = resolved_primary.get("primary_action") if isinstance(resolved_primary, dict) else None
    if isinstance(raw_primary, dict) and raw_primary.get("kind") != "first_material":
        route = raw_primary.get("route") or ""
        if isinstance(route, str) and route:
            if route.startswith("/review"):
                kind = "review"
            elif route.startswith("/lesson/"):
                kind = "lesson"
            else:
                kind = "task"
            subtitle_parts: list[str] = []
            est = raw_primary.get("estimated_minutes")
            if est:
                subtitle_parts.append(f"预计 {int(est)} 分钟")
            handoff = str(raw_primary.get("handoff") or "").strip()
            if handoff:
                subtitle_parts.append(handoff)
            subtitle = " · ".join(subtitle_parts) or str(raw_primary.get("badge") or "今日主行动")
            return NextActionResponse(
                kind=kind,
                title=str(raw_primary.get("title") or ""),
                subtitle=subtitle,
                target=route,
                reason="今日主行动",
            )

    snapshot = await _course_snapshot(db, user_id)
    courses: list[dict] = snapshot["courses"]
    primary_id = snapshot["primary_goal_id"]
    primary = next(
        (course for course in courses if course["goal_id"] == primary_id),
        courses[0] if courses else None,
    )

    # 1. An in-progress lesson: the current chapter exists and has no completion record.
    if primary and primary.get("current_chapter"):
        chapter_id = int(primary["current_chapter"]["id"])
        completed = await db.scalar(
            select(func.count(Task.id)).where(
                Task.goal_id == primary["goal_id"],
                Task.chapter_id == chapter_id,
                Task.status == "completed",
            )
        )
        if not completed:
            chapter = primary["current_chapter"]
            est_minutes = (primary.get("next_chapter") or {}).get("est_minutes") or 25
            progress = primary["progress"]
            return NextActionResponse(
                kind="lesson",
                title=f"继续{chapter['title']}",
                subtitle=f"预计 {est_minutes} 分钟 · 进度 {progress['done']}/{progress['total']}",
                target=f"/lesson/{primary['goal_id']}/{chapter_id}",
                reason="上次学到一半",
            )

    today = await user_today(db, user_id)
    rows = await load_daily_task_rows(db, user_id=user_id, day=today, max_roadmap=None)
    pending = [
        (task, material_id) for task, material_id in rows
        if task.status != "completed" and task.task_type in ("learn", "practice", None)
    ]

    # 2. Today's unfinished reading/practice task.
    if pending:
        task, material_id = pending[0]
        minutes = int(task.estimated_minutes or 25)
        if task.chapter_id and task.goal_id:
            target = f"/lesson/{task.goal_id}/{task.chapter_id}"
        elif material_id:
            target = f"/materials?id={material_id}"
        else:
            target = f"/pomodoro?task_id={task.id}"
        return NextActionResponse(
            kind="task",
            title=task.title,
            subtitle=f"今天安排 · 预计 {minutes} 分钟",
            target=target,
            reason="今天的任务还没完成",
        )

    # 3. A backlog of due reviews.
    due = await count_due_reviews(db, user_id, utc_now_db())
    if due > 8:
        return NextActionResponse(
            kind="review",
            title=f"清掉 {due} 项到期复习",
            subtitle="趁记忆还热，先复习一遍",
            target="/review",
            reason="到期复习已经积压",
        )

    # 4. Everything is done. Offer the post-study reflection entry.
    if courses:
        return NextActionResponse(
            kind="done",
            title="今天学完了",
            subtitle="可以加练，或者找教练复盘",
            target="/coach",
            reason="今日任务已清空",
        )

    # 5. No course yet.
    return NextActionResponse(
        kind="create_course",
        title="建第一门课",
        subtitle="选一本资料，定一个目标",
        target="/materials",
        reason="还没有课程",
    )
