"""Lesson page API: chapter lesson pack, neighbors, progress and completion."""
from __future__ import annotations

import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.i18n import language_instruction, user_locale
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.user import User
from app.schemas.lesson import (
    LessonChapter,
    LessonChapterRef,
    LessonCompleteResult,
    LessonDetail,
    LessonGenerateResult,
    LessonNeighbors,
    LessonPack,
    LessonProgress,
)
from app.services.chapter_text import resolve_chapter_text
from app.services.pdf_figures import chapter_figures
from app.services.lesson_pack import generate_lesson_pack
from app.services.task_completion import complete_task
from app.services.user_today import user_today
from app.utils.mutation_lock import lock_user_mutation
from app.utils.paths import from_repo_relative, get_uploads_dir

router = APIRouter(prefix="/api/lessons", tags=["lessons"])

ACTIVE_GOAL_STATUSES = ("active", "paused")


async def _owned_chapter(db: AsyncSession, user_id: int, chapter_id: int) -> tuple[Chapter, Material]:
    chapter = await db.scalar(
        select(Chapter)
        .join(Material, Material.id == Chapter.material_id)
        .where(Chapter.id == chapter_id, Material.user_id == user_id)
    )
    if chapter is None:
        raise HTTPException(404, "Chapter not found")
    material = await db.get(Material, int(chapter.material_id))
    return chapter, material


async def _ordered_chapters(db: AsyncSession, material_id: int) -> list[Chapter]:
    return list((await db.execute(
        select(Chapter)
        .where(Chapter.material_id == material_id)
        .order_by(Chapter.order_index.asc(), Chapter.id.asc())
    )).scalars().all())


async def _goal_for_chapter(
    db: AsyncSession, user_id: int, material_id: int, chapter_id: int,
) -> Optional[Goal]:
    goals = list((await db.execute(
        select(Goal)
        .where(
            Goal.user_id == user_id,
            Goal.material_id == material_id,
            Goal.status.in_(ACTIVE_GOAL_STATUSES),
        )
        .order_by(Goal.updated_at.desc(), Goal.id.desc())
    )).scalars().all())
    for goal in goals:
        if goal.plan_current_chapter_id is not None and int(goal.plan_current_chapter_id) == chapter_id:
            return goal
    return goals[0] if goals else None


def _progress(goal: Optional[Goal], ordered: list[Chapter]) -> LessonProgress:
    total = len(ordered)
    if goal is None or not total:
        return LessonProgress(done=0, total=total, percent=0, goal_title=goal.title if goal else "")
    if (goal.status or "") == "completed":
        return LessonProgress(done=total, total=total, percent=100, goal_title=goal.title)
    done = 0
    if goal.plan_current_chapter_id is not None:
        current_id = int(goal.plan_current_chapter_id)
        for index, chapter in enumerate(ordered):
            if int(chapter.id) == current_id:
                # plan_current 是"正在学/下一章"，已完成 = 它之前的章节数
                done = index
                break
    return LessonProgress(
        done=done,
        total=total,
        percent=round(done * 100 / total),
        goal_title=goal.title,
    )


def _with_position(progress: LessonProgress, ordered: list[Chapter], chapter_id: int) -> LessonProgress:
    index = next((i for i, chapter in enumerate(ordered) if int(chapter.id) == chapter_id), -1)
    progress.position = index + 1 if index >= 0 else 0
    return progress


def _neighbors(ordered: list[Chapter], chapter_id: int) -> LessonNeighbors:
    index = next((i for i, chapter in enumerate(ordered) if int(chapter.id) == chapter_id), -1)
    if index < 0:
        return LessonNeighbors()
    prev = ordered[index - 1] if index > 0 else None
    nxt = ordered[index + 1] if index + 1 < len(ordered) else None
    return LessonNeighbors(
        prev=LessonChapterRef(id=prev.id, title=prev.title) if prev else None,
        next=LessonChapterRef(id=nxt.id, title=nxt.title) if nxt else None,
    )


def _page_count(content: str | None) -> Optional[int]:
    pages = {int(number) for number in re.findall(r"\[第\s*(\d+)\s*页\]", content or "")}
    return len(pages) or None


@router.get("/chapters/{chapter_id}", response_model=LessonDetail)
async def get_lesson(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    chapter, material = await _owned_chapter(db, user_id, chapter_id)
    text, _derived = resolve_chapter_text(material.content, chapter)
    ordered = await _ordered_chapters(db, int(chapter.material_id))
    goal = await _goal_for_chapter(db, user_id, int(chapter.material_id), chapter_id)
    latest_attempt_id = await db.scalar(
        select(ChapterQuizAttempt.id)
        .where(
            ChapterQuizAttempt.user_id == user_id,
            ChapterQuizAttempt.chapter_id == chapter_id,
        )
        .order_by(ChapterQuizAttempt.id.desc())
        .limit(1)
    )
    pack = LessonPack.model_validate(chapter.lesson_json) if chapter.lesson_json else None
    figures = []
    if material.file_path:
        assets_dir = get_uploads_dir().resolve() / "material_assets" / str(int(chapter.material_id))
        try:
            figures = chapter_figures(
                int(chapter.material_id), from_repo_relative(material.file_path), text, assets_dir
            )
        except Exception:
            figures = []
    return LessonDetail(
        chapter=LessonChapter(
            id=chapter.id,
            title=chapter.title,
            order_index=chapter.order_index,
            content=text,
            page_count=_page_count(text),
        ),
        lesson=pack,
        neighbors=_neighbors(ordered, chapter_id),
        progress=_with_position(_progress(goal, ordered), ordered, chapter_id),
        latest_attempt_id=int(latest_attempt_id) if latest_attempt_id is not None else None,
        figures=figures,
    )


@router.post("/chapters/{chapter_id}/generate", response_model=LessonGenerateResult)
async def generate_lesson(
    chapter_id: int,
    force: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    chapter, material = await _owned_chapter(db, user_id, chapter_id)
    if chapter.lesson_json and not force:
        return LessonGenerateResult(lesson=LessonPack.model_validate(chapter.lesson_json), cached=True)

    provider = None
    try:
        provider = await AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)
        language = language_instruction(await user_locale(db, user_id))
        await db.commit()
        text, _derived = resolve_chapter_text(material.content, chapter)
        pack = await generate_lesson_pack(provider, chapter, material, language, chapter_text=text)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - model failure is a 502, never fabricated output
        raise HTTPException(502, "课时包生成失败") from exc
    finally:
        if provider is not None:
            await close_provider_safely(provider)

    await lock_user_mutation(db, user_id)
    chapter, _material = await _owned_chapter(db, user_id, chapter_id)
    chapter.lesson_json = pack.model_dump(mode="json")
    await db.flush()
    await db.commit()
    return LessonGenerateResult(lesson=pack, cached=False)


@router.post("/chapters/{chapter_id}/complete", response_model=LessonCompleteResult)
async def complete_lesson(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    chapter, _material = await _owned_chapter(db, user_id, chapter_id)
    ordered = await _ordered_chapters(db, int(chapter.material_id))
    goal = await _goal_for_chapter(db, user_id, int(chapter.material_id), chapter_id)
    neighbors = _neighbors(ordered, chapter_id)

    if goal is not None:
        current_id = int(goal.plan_current_chapter_id) if goal.plan_current_chapter_id else None
        is_start = current_id is None and bool(ordered) and int(ordered[0].id) == chapter_id
        if current_id == chapter_id or is_start:
            if neighbors.next is not None:
                goal.plan_current_chapter_id = neighbors.next.id
            else:
                goal.status = "completed"
            await db.flush()

    today = await user_today(db, user_id)
    pending_tasks = list((await db.execute(
        select(Task)
        .join(Goal, Goal.id == Task.goal_id)
        .where(
            Goal.user_id == user_id,
            Task.chapter_id == chapter_id,
            Task.planned_date == today,
            Task.status == "pending",
        )
        .order_by(Task.id.asc())
    )).scalars().all())
    completed_task_ids: list[int] = []
    for task in pending_tasks:
        result = await complete_task(db, user_id, task, source="lesson")
        if result.newly_completed:
            completed_task_ids.append(int(task.id))

    await db.flush()
    return LessonCompleteResult(
        next_chapter=neighbors.next,
        progress=_with_position(_progress(goal, ordered), ordered, chapter_id),
        completed_task_ids=completed_task_ids,
    )
