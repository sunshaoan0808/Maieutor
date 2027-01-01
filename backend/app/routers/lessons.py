"""Lesson page API: chapter lesson pack, neighbors, progress and completion."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.i18n import language_instruction, user_locale
from app.models.anki import AnkiCard
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.user import User
from app.schemas.highlight import HighlightItem, HighlightList
from app.schemas.lesson import (
    ChapterGroupChatLine,
    ChapterGroupChatOut,
    LessonAnnotationItem,
    LessonAnnotationList,
    LessonBookmarkItem,
    LessonBookmarkList,
    LessonBundleOut,
    LessonCardsResult,
    LessonChapter,
    LessonChapterRef,
    LessonCompleteResult,
    LessonDetail,
    LessonDiscussionOut,
    LessonDiscussionQuestionIn,
    LessonGenerateResult,
    LessonNeighbors,
    LessonPack,
    LessonProgress,
    LessonTutorActionIn,
    LessonTutorOut,
    LessonWrapupOut,
)
from app.services.chapter_text import resolve_chapter_span
from app.services.pdf_figures import chapter_figures
from app.services import (
    highlight_service,
    lesson_discussion_service,
    lesson_tutor_service,
    lesson_wrapup_service,
    reading_state_service,
)
from app.services.lesson_pack import generate_lesson_pack
from app.services.pilot_gate import is_pilot_task, task_has_passed_evaluation
from app.services.task_completion import complete_task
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


def _next_cards_due_at() -> datetime:
    """制卡首次到期：东八区次日 06:00，换算成 naive UTC 存库。"""
    now_cst = datetime.now(timezone.utc) + timedelta(hours=8)
    next_six_cst = (now_cst + timedelta(days=1)).replace(
        hour=6, minute=0, second=0, microsecond=0
    )
    return (next_six_cst - timedelta(hours=8)).replace(tzinfo=None)


async def _lesson_detail(
    db: AsyncSession,
    user_id: int,
    chapter_id: int,
    chapter: Chapter,
    material: Material,
    goal_id: Optional[int] = None,
) -> LessonDetail:
    text, _derived, source_start = resolve_chapter_span(material.content, chapter)
    ordered = await _ordered_chapters(db, int(chapter.material_id))
    if goal_id is not None:
        goal = await _completion_goal(db, user_id, int(material.id), goal_id)
    else:
        goal = await _goal_for_chapter(db, user_id, int(material.id), chapter_id)
        if goal is None:
            goal = await _completion_goal(db, user_id, int(material.id), None)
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
    tag = f"chapter:{chapter_id}"
    existing_cards = await db.scalar(
        select(func.count(AnkiCard.id)).where(
            AnkiCard.user_id == user_id,
            AnkiCard.tags.is_not(None),
            or_(
                AnkiCard.tags == tag,
                AnkiCard.tags.like(f"{tag},%"),
                AnkiCard.tags.like(f"%,{tag}"),
                AnkiCard.tags.like(f"%,{tag},%"),
            ),
        )
    )
    figures = []
    if material.file_path:
        assets_dir = get_uploads_dir().resolve() / "material_assets" / str(int(chapter.material_id))
        try:
            figures = chapter_figures(
                int(chapter.material_id), from_repo_relative(material.file_path), text, assets_dir
            )
        except Exception:
            figures = []
    # Never use a guessed course or choose between several unfinished tasks.
    practice_task_id = None
    if goal_id is not None and goal is not None and goal.status == 'active':
        matches = (await db.scalars(select(Task.id).where(
            Task.goal_id == goal.id, Task.chapter_id == chapter_id,
            Task.status.in_(['pending', 'in_progress']),
            Task.task_type.in_(['learn', 'practice']),
            or_(Task.planner_origin.is_(None), Task.planner_origin != 'remediation'),
        ).limit(2))).all()
        if len(matches) == 1:
            practice_task_id = matches[0]
    return LessonDetail(
        practice_task_id=practice_task_id,
        chapter=LessonChapter(
            id=chapter.id,
            material_id=int(chapter.material_id),
            title=chapter.title,
            order_index=chapter.order_index,
            content=text,
            page_count=_page_count(text),
            page_start=chapter.page_start,
            page_end=chapter.page_end,
            source_start=source_start,
            # 材料全文长度：前端用它把「章内偏移」换算成和阅读器一致的百分比，
            # 两个视图共用同一行 material_reading_progress 时不至于互相跳数字。
            material_length=len(material.content or ""),
        ),
        lesson=pack,
        neighbors=_neighbors(ordered, chapter_id),
        progress=_with_position(_progress(goal, ordered), ordered, chapter_id),
        latest_attempt_id=int(latest_attempt_id) if latest_attempt_id is not None else None,
        figures=figures,
        existing_cards=int(existing_cards or 0),
    )


@router.get("/chapters/{chapter_id}", response_model=LessonDetail)
async def get_lesson(
    chapter_id: int,
    goal_id: Optional[int] = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    chapter, material = await _owned_chapter(db, user_id, chapter_id)
    return await _lesson_detail(db, user_id, chapter_id, chapter, material, goal_id)


@router.get("/chapters/{chapter_id}/bundle", response_model=LessonBundleOut)
async def get_lesson_bundle(
    chapter_id: int,
    goal_id: Optional[int] = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """课时页首屏聚合读：单章详情 + 结课（可为空）+ 当前资料下全部划线/批注/书签。"""
    user_id = int(current_user.id)
    chapter, material = await _owned_chapter(db, user_id, chapter_id)
    lesson = await _lesson_detail(db, user_id, chapter_id, chapter, material, goal_id)
    material_id = int(chapter.material_id)
    wrapup = await lesson_wrapup_service.get_wrapup(db, user_id, chapter_id)
    highlights = await highlight_service.list_highlights(
        db, user_id=user_id, material_id=material_id
    )
    annotations = await reading_state_service.list_annotations(
        db, user_id=user_id, material_id=material_id
    )
    bookmarks = await reading_state_service.list_bookmarks(
        db, user_id=user_id, material_id=material_id
    )
    return LessonBundleOut(
        lesson=lesson,
        wrapup=_wrapup_out(wrapup) if wrapup is not None else None,
        highlights=HighlightList(
            items=[HighlightItem.model_validate(row) for row in highlights]
        ),
        annotations=LessonAnnotationList(
            items=[LessonAnnotationItem.model_validate(row) for row in annotations]
        ),
        bookmarks=LessonBookmarkList(
            items=[LessonBookmarkItem.model_validate(row) for row in bookmarks]
        ),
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
        text, _derived, _source_start = resolve_chapter_span(material.content, chapter)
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


async def _completion_goal(
    db: AsyncSession, user_id: int, material_id: int, goal_id: Optional[int],
) -> Optional[Goal]:
    owned = select(Goal).where(Goal.user_id == user_id, Goal.material_id == material_id)
    if goal_id is not None:
        from app.services.learning_candidates import goal_material_ids

        goal = await db.scalar(select(Goal).where(Goal.user_id == user_id, Goal.id == goal_id))
        if goal is None or material_id not in await goal_material_ids(db, user_id, goal):
            raise HTTPException(404, "Goal not found")
        return goal

    # A legacy retry must not switch to a different active course after completion.
    goals = (await db.scalars(owned.where(Goal.status.in_(("active", "completed")))
                              .order_by(Goal.updated_at.desc(), Goal.id.desc()))).all()
    if len(goals) > 1 and any(goal.status == "active" for goal in goals):
        raise HTTPException(409, "Multiple courses for this material; specify goal_id")
    return goals[0] if goals else None


@router.post("/chapters/{chapter_id}/complete", response_model=LessonCompleteResult)
async def complete_lesson(
    chapter_id: int,
    goal_id: Optional[int] = Query(None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    await lock_user_mutation(db, user_id)
    chapter, _material = await _owned_chapter(db, user_id, chapter_id)
    ordered = await _ordered_chapters(db, int(chapter.material_id))
    goal = await _completion_goal(db, user_id, int(chapter.material_id), goal_id)
    neighbors = _neighbors(ordered, chapter_id)

    pending_tasks: list[Task] = []
    if goal is not None and goal.status == "active":
        current_id = int(goal.plan_current_chapter_id) if goal.plan_current_chapter_id else None
        is_start = current_id is None and bool(ordered) and int(ordered[0].id) == chapter_id
        # A single book cannot advance or complete the entire folder.
        if goal.material_id is not None and (current_id == chapter_id or is_start):
            if neighbors.next is not None:
                goal.plan_current_chapter_id = neighbors.next.id
            else:
                goal.status = "completed"
            await db.flush()

        pending_tasks = list((await db.scalars(
            select(Task).where(
                Task.goal_id == goal.id,
                Task.status.in_(("pending", "in_progress")),
                or_(Task.chapter_id == chapter_id, Task.chapter_id.is_(None)),
            ).order_by(Task.id.asc())
        )).all())

    completed_task_ids: list[int] = []
    for task in pending_tasks:
        if task.chapter_id is None:
            ref = task.source_ref if isinstance(task.source_ref, dict) else {}
            if str(ref.get("chapter_id")).strip() != str(chapter_id):
                continue
        # Pilot tasks are completed only through the >=80 acceptance flow;
        # "finish lesson" may advance the lesson but must not bypass eval.
        if await is_pilot_task(db, task) and not await task_has_passed_evaluation(
            db, user_id, int(task.id),
        ):
            continue
        # Preserve chapter attribution for the event and review schedule.
        task.chapter_id = chapter_id
        result = await complete_task(db, user_id, task, source="lesson")
        if result.newly_completed:
            completed_task_ids.append(int(task.id))

    await db.flush()
    return LessonCompleteResult(
        next_chapter=neighbors.next,
        progress=_with_position(_progress(goal, ordered), ordered, chapter_id),
        completed_task_ids=completed_task_ids,
    )


@router.post("/chapters/{chapter_id}/cards", response_model=LessonCardsResult)
async def create_lesson_cards(
    chapter_id: int,
    count: int = Query(3, ge=1, le=5),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """学完一课一键制卡：从 terms、错题、key_points 里挑 count 张（默认 3，上限 5）。

    纯本地拼装，不调模型，所以没有算力成本；限制张数只是为了让卡片别过载。
    """
    user_id = int(current_user.id)
    chapter, _material = await _owned_chapter(db, user_id, chapter_id)
    
    # 1) 从 chapter.lesson_json 读取 LessonPack
    if not chapter.lesson_json:
        raise HTTPException(404, "Chapter has no lesson pack")
    pack = LessonPack.model_validate(chapter.lesson_json)
    
    # 2) 收集候选卡片
    candidates = []
    
    # a. 主来源：terms (3-5 张)
    for term in pack.terms:
        candidates.append(("terms", term.term, term.definition))
    
    # b. 次来源：该章最近一次自测的错题
    latest_attempt = await db.scalar(
        select(ChapterQuizAttempt)
        .where(
            ChapterQuizAttempt.user_id == user_id,
            ChapterQuizAttempt.chapter_id == chapter_id,
            ChapterQuizAttempt.status == "completed",
        )
        .order_by(ChapterQuizAttempt.id.desc())
        .limit(1)
    )
    if latest_attempt and latest_attempt.grade_json:
        items = latest_attempt.grade_json.get("items", [])
        for item in items:
            if item.get("verdict") != "correct":
                candidates.append(("wrong", item.get("question", ""), item.get("reference_answer", "")))
    
    # c. 兜底：key_points (仅当 terms + 错题 < 3 张时)
    terms_wrong_count = len([c for c in candidates if c[0] in ("terms", "wrong")])
    if terms_wrong_count < 3:
        for kp in pack.key_points:
            candidates.append(("key_points", kp, pack.summary[:200]))
    
    # 去重：同一 user 下 front 已存在于 AnkiCard 的跳过
    existing_fronts = set()
    if candidates:
        fronts = [c[1] for c in candidates]
        result = await db.execute(
            select(AnkiCard.front).where(AnkiCard.user_id == user_id, AnkiCard.front.in_(fronts))
        )
        existing_fronts = {row[0] for row in result.all()}
    
    # 顺序：terms -> wrong -> key_points，截断到 count 张
    created_cards = []
    skipped = 0
    available = 0
    now = _next_cards_due_at()
    for source, front, back in candidates:
        if front in existing_fronts:
            skipped += 1
            existing_fronts.add(front)
            continue
        available += 1
        if len(created_cards) >= count:
            continue
        card = AnkiCard(
            user_id=user_id,
            front=front,
            back=back,
            source="lesson",
            tags=f"chapter:{chapter_id}",
            due_at=now,
        )
        db.add(card)
        await db.flush()
        created_cards.append(card)
        existing_fronts.add(front)
    
    await db.commit()
    
    return LessonCardsResult(
        created=len(created_cards),
        cards=[{"id": c.id, "front": c.front, "back": c.back} for c in created_cards],
        available=available,
        skipped=skipped,
    )


def _wrapup_out(row) -> LessonWrapupOut:
    return LessonWrapupOut(
        id=int(row.id),
        chapter_id=int(row.chapter_id),
        diary_md=row.diary_md or "",
        group_lines=[line for line in (row.group_lines or []) if isinstance(line, dict)],
        next_hook=row.next_hook or "",
        degraded=bool(row.degraded),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/chapters/{chapter_id}/groupchat", response_model=ChapterGroupChatOut)
async def get_chapter_groupchat(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按章节读群聊记录：只读 lesson_wrapups，不触发生成；无记录则 ready=false。"""
    user_id = int(current_user.id)
    chapter, _material = await _owned_chapter(db, user_id, chapter_id)
    row = await lesson_wrapup_service.get_wrapup(db, user_id, chapter_id)
    raw_lines = row.group_lines if row is not None and isinstance(row.group_lines, list) else []
    lines = [
        ChapterGroupChatLine(
            speaker=str(line.get("speaker") or ""),
            text=str(line.get("text") or ""),
            kind=str(line.get("kind") or "speech"),
        )
        for line in raw_lines
        if isinstance(line, dict)
    ]
    return ChapterGroupChatOut(
        chapter_id=chapter_id,
        title=str(chapter.title or ""),
        ready=bool(lines),
        lines=lines,
        generated_at=row.updated_at if row is not None else None,
    )


@router.get("/chapters/{chapter_id}/wrapup", response_model=LessonWrapupOut)
async def get_chapter_wrapup(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """本课结课三件套；没生成过返回 404，由前端决定是否生成。"""
    user_id = int(current_user.id)
    await _owned_chapter(db, user_id, chapter_id)
    row = await lesson_wrapup_service.get_wrapup(db, user_id, chapter_id)
    if row is None:
        raise HTTPException(404, "Wrapup not found")
    return _wrapup_out(row)


@router.post("/chapters/{chapter_id}/wrapup", response_model=LessonWrapupOut, status_code=201)
async def create_chapter_wrapup(
    chapter_id: int,
    response: Response,
    force: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """生成结课三件套。已有则直接返回，force=true 原地重生成（id 不变）。

    新建返回 201，已有/重生成返回 200 —— 状态码本身就是"这次有没有建"的信号。
    """
    user_id = int(current_user.id)
    row, created = await lesson_wrapup_service.generate_wrapup(
        db, user_id, chapter_id, force=bool(force)
    )
    if not created:
        response.status_code = 200
    return _wrapup_out(row)


@router.get("/chapters/{chapter_id}/discussion", response_model=LessonDiscussionOut)
async def get_chapter_discussion(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """讨论课首屏：入群闲聊 + 历史 turns + 今日（UTC+8）算力；不触发生成。"""
    user_id = int(current_user.id)
    return await lesson_discussion_service.get_discussion(db, user_id, chapter_id)


@router.post("/chapters/{chapter_id}/discussion")
async def post_chapter_discussion(
    chapter_id: int,
    payload: LessonDiscussionQuestionIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """向同伴提问：SSE 推送翻书/联网阶段与最终结果；先落库再发结果帧。"""
    user_id = int(current_user.id)
    _chapter, material = await _owned_chapter(db, user_id, chapter_id)
    return StreamingResponse(
        lesson_discussion_service.stream_discussion(
            db, user_id, chapter_id, int(material.id), payload.question
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/chapters/{chapter_id}/tutor", response_model=LessonTutorOut)
async def get_chapter_tutor(
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """教练首屏：会话状态 + 历史 turns + 今日（UTC+8）算力。"""
    user_id = int(current_user.id)
    return await lesson_tutor_service.get_tutor_state(db, user_id, chapter_id)


@router.post("/chapters/{chapter_id}/tutor")
async def post_chapter_tutor(
    chapter_id: int,
    payload: LessonTutorActionIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """教练交互：start / answer / hint，SSE 推送。"""
    user_id = int(current_user.id)
    _chapter, material = await _owned_chapter(db, user_id, chapter_id)
    return StreamingResponse(
        lesson_tutor_service.stream_tutor(
            db, user_id, chapter_id, int(material.id), payload
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
