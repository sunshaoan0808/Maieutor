"""复习任务路由（基于 review_schedule）"""
from app.utils.utc import utc_now_db
from datetime import datetime
from typing import Any, Optional
from typing import Annotated

from uuid import UUID
from app.services.review_attempts import (
    claim_page_review, complete_page_claim, reserve_review_attempt, finish_review_attempt, replay_review_attempt,
)
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload

from app.database import get_db
from app.i18n import t, user_locale
from app.config import settings
from app.models.anki import AnkiCard
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.material import Chapter, Material
from app.auth import get_current_user
from app.models.user import User
from app.services.review_scheduler import apply_review
from app.services.review_lineage_service import apply_recall_rating, assess_chapter_review, build_two_step_variant_review
from app.services.review_schedule_identity import ensure_review_schedule
from app.services.review_due_count import count_due_reviews
from app.services.chapter_mastery_service import get_chapter_mastery
from app.services.learning_event_service import (
    CanonicalEventType,
    record_review_completed_event,
    record_review_scheduled_event,
)
from app.services.coach_action_attempt_service import bind_coach_attempt_to_domain_event
from app.services.projection_outbox_service import process_event_projection
from app.utils.error_safety import redact_sensitive_text
from app.utils.utc import to_db_utc, to_utc_iso

router = APIRouter()


class ReviewCompleteRequest(BaseModel):
    attempt_id: UUID
    expected_due_at: datetime | None = None
    quality: int  # 0-5
    user_answer: str | None = Field(None, max_length=500)
    used_hint: bool | None = None
    answer_revealed_before_attempt: bool | None = None
    lineage_explanation: str | None = Field(None, max_length=600)
    coach_action_attempt_id: str | None = Field(None, max_length=40)


class ChapterEnqueueRequest(BaseModel):
    scheduled_date: Optional[datetime] = None


async def _link_coach_review_attempt(
    db: AsyncSession,
    user_id: int,
    attempt_id: str | None,
    completed_event: dict[str, Any],
) -> None:
    """Link a review completion only after the canonical event was persisted."""

    if not attempt_id:
        return
    try:
        await bind_coach_attempt_to_domain_event(
            db,
            user_id,
            attempt_id,
            event_id=int(completed_event["id"]),
            event_type=CanonicalEventType.REVIEW_COMPLETED,
            outcome="completed",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(exc)) from exc


def _to_iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc_iso(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return None


def _to_task_item(
    task: ReviewSchedule,
    wrong: Optional[WrongQuestion] = None,
    chapter: Optional[Chapter] = None,
    locale: str = 'zh-CN',
) -> dict:
    content = ""
    chapter_title = t("未分类",locale)
    mastery_status = "not_mastered"
    wrong_count = 0
    review_count = 0

    if wrong:
        question = wrong.__dict__.get("question")
        if question:
            content = question.content or ""
            chapter = question.__dict__.get("chapter")
            chapter_title = chapter.title if chapter else t("未分类",locale)
        mastery_status = wrong.mastery_status or "not_mastered"
        wrong_count = wrong.wrong_count or 0
        review_count = wrong.review_count or 0
    elif chapter:
        content = chapter.title or t("章节复习",locale)
        chapter_title = chapter.title or t("未分类",locale)
        # Legacy chapter scores are not a calibrated mastery estimate.
        mastery_status = None

    return {
        "task_id": task.id,
        "item_type": task.item_type,
        "item_id": task.item_id,
        "scheduled_date": _to_iso(getattr(task, "scheduled_date", None)),
        "interval_days": task.interval_days,
        "ease_factor": task.ease_factor,
        "repetitions": task.repetitions,
        "status": task.status,
        "content": content,
        "chapter_title": chapter_title,
        "mastery_status": mastery_status,
        "wrong_count": wrong_count,
        "review_count": review_count,
        "chapter_mastery_level": None,
        "last_wrong_at": _to_iso(getattr(wrong, "last_wrong_at", None)) if wrong else None,
        "next_review_at": _to_iso(getattr(wrong, "next_review_at", None)) if wrong else None,
        # A legacy/manual marker is not proof of an independent answer.
        "honest_status": "unverified",
        "honest_status_label": t("待独立验证", locale),
    }


@router.get("/due-count")
async def get_due_review_count(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return count of due review items for badge display."""
    return {"due_count": await count_due_reviews(db, int(current_user.id), utc_now_db())}


@router.get("/tasks")
async def list_review_tasks(
    scope: str = Query("due", pattern="^(due|all)$"),
    item_type: str = Query("all", pattern="^(all|question|chapter)$"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    task_id: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
):
    now = utc_now_db()
    query = select(ReviewSchedule).where(
        ReviewSchedule.user_id == current_user.id,
        ReviewSchedule.is_archived == False,
        ReviewSchedule.status != "skipped",
    )
    if item_type != "all":
        query = query.where(ReviewSchedule.item_type == item_type)
    if task_id is not None:
        query = query.where(ReviewSchedule.id == task_id)
    if scope == "due":
        # Match the badge's canonical meaning: only pending and overdue.
        query = query.where(ReviewSchedule.status == "pending", ReviewSchedule.scheduled_date <= now)
    query = query.order_by(ReviewSchedule.scheduled_date.asc(), ReviewSchedule.id).offset(skip).limit(limit)

    result = await db.execute(query)
    tasks = result.scalars().all()

    # Batch preload wrong_questions and chapters to avoid N+1
    question_item_ids = [t.item_id for t in tasks if t.item_type == "question"]
    chapter_item_ids = [t.item_id for t in tasks if t.item_type == "chapter"]

    wq_map = {}
    if question_item_ids:
        wq_result = await db.execute(
            select(WrongQuestion)
            .join(Question, Question.id == WrongQuestion.question_id)
            .join(Chapter, Chapter.id == Question.chapter_id)
            .join(Material, Material.id == Chapter.material_id)
            .options(selectinload(WrongQuestion.question).selectinload(Question.chapter))
            .where(
                WrongQuestion.id.in_(question_item_ids),
                Question.user_id == current_user.id,
                Material.user_id == current_user.id,
                WrongQuestion.user_id == current_user.id,
                WrongQuestion.retracted_at.is_(None),
            )
        )
        wq_map = {wq.id: wq for wq in wq_result.scalars().all()}

    ch_map = {}
    if chapter_item_ids:
        ch_result = await db.execute(
            select(Chapter)
            .join(Material, Chapter.material_id == Material.id)
            .where(
                Chapter.id.in_(chapter_item_ids),
                Material.user_id == current_user.id,
            )
        )
        ch_map = {c.id: c for c in ch_result.scalars().all()}

    out = []
    locale = await user_locale(db, int(current_user.id))
    for task in tasks:
        if task.item_type == "question":
            wrong = wq_map.get(task.item_id)
            if wrong is None:
                continue
            out.append(_to_task_item(task, wrong=wrong, locale=locale))
        elif task.item_type == "chapter":
            chapter = ch_map.get(task.item_id)
            if chapter is not None:
                out.append(_to_task_item(task, chapter=chapter, locale=locale))
    return out


@router.post("/tasks/{task_id}/complete")
async def complete_review_task(
    task_id: int,
    body: ReviewCompleteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    operation = await reserve_review_attempt(db, int(current_user.id), f"/api/review/tasks/{task_id}/complete", body)
    if operation.replay is not None:
        return operation.replay
    if body.quality < 0 or body.quality > 5:
        raise HTTPException(status_code=400, detail="quality 必须在 0-5")

    task_result = await db.execute(
        select(ReviewSchedule).execution_options(populate_existing=True).where(
            ReviewSchedule.id == task_id,
            ReviewSchedule.user_id == current_user.id,
        )
    )
    task = task_result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="复习任务不存在")

    if task.is_archived or task.status == "skipped":
        raise HTTPException(409, "这项复测目前无法作答，请回到今天查看最新安排。")
    task_type = str(getattr(task, "item_type", ""))
    if task_type not in ("question", "chapter"):
        raise HTTPException(status_code=400, detail="暂不支持该任务类型")

    now = utc_now_db()
    scheduled_for = task.scheduled_date or now
    wrong = None
    chapter = None
    claim = None
    if task_type == "chapter":
        if body.expected_due_at and to_db_utc(body.expected_due_at) != task.scheduled_date:
            raise HTTPException(409, "复习计划已变更，请重新打开复习")
        chapter_result = await db.execute(
            select(Chapter)
            .join(Material, Chapter.material_id == Material.id)
            .where(Chapter.id == task.item_id, Material.user_id == current_user.id)
        )
        chapter = chapter_result.scalar_one_or_none()
        if not chapter:
            raise HTTPException(status_code=404, detail="关联章节不存在")

        # Preserve this self-rating as review evidence, not a chapter percentage.
        mastery_before = await get_chapter_mastery(db, int(current_user.id), chapter.id)

    else:
        wrong = await db.scalar(
            select(WrongQuestion).execution_options(populate_existing=True)
            .options(selectinload(WrongQuestion.question).selectinload(Question.chapter))
            .where(WrongQuestion.id == task.item_id, WrongQuestion.user_id == current_user.id,
                   WrongQuestion.retracted_at.is_(None))
        )
        if not wrong:
            raise HTTPException(status_code=404, detail="关联错题不存在")
        claim = await claim_page_review(db, int(current_user.id), "review_schedule", task.id, scheduled_for, body, now)
        if claim and not claim["claimed"]:
            locale = await user_locale(db, int(current_user.id))
            return await finish_review_attempt(db, operation, {
                **_to_task_item(task, wrong, locale=locale), "already_scheduled": True, "schedule_updated": False,
                "review_event_id": claim["receipt"].get("review_event_id"), "next_review_at": to_utc_iso(scheduled_for),
            })

    recall = apply_recall_rating(
        task, now, quality=body.quality, user_answer=body.user_answer, used_hint=body.used_hint,
        answer_revealed_before_attempt=body.answer_revealed_before_attempt,
    )
    schedule = recall.schedule
    if wrong is not None:
        wrong.review_count = (wrong.review_count or 0) + 1
        wrong.next_review_at = schedule.due_at
    await db.flush()

    completed_event = await record_review_completed_event(
        db,
        int(current_user.id),
        entity_type="review_schedule",
        entity_id=int(task.id),
        scheduled_for=scheduled_for,
        source="review_router",
        quality=body.quality,
        effective_quality=recall.effective_quality,
        verification=recall.verification,
        used_hint=body.used_hint,
        answer_revealed_before_attempt=body.answer_revealed_before_attempt,
        user_answer=body.user_answer,
        item_type=task.item_type,
        item_id=task.item_id,
        next_due_at=schedule.due_at,
        scheduler=schedule.algorithm,
        concept_id=wrong.concept_id if wrong is not None else None,
        occurred_at=now,
    )
    await complete_page_claim(db, int(current_user.id), claim, completed_event, schedule)
    await _link_coach_review_attempt(
        db,
        int(current_user.id),
        body.coach_action_attempt_id,
        completed_event,
    )
    await process_event_projection(
        db,
        user_id=int(current_user.id),
        source_event_id=int(completed_event["id"]),
        max_attempts=settings.OUTBOX_WORKER_MAX_ATTEMPTS,
        retry_policy_version=settings.OUTBOX_WORKER_RETRY_POLICY_VERSION,
    )
    await record_review_scheduled_event(
        db,
        int(current_user.id),
        entity_type="review_schedule",
        entity_id=int(task.id),
        due_at=schedule.due_at,
        source="review_router",
        item_type=task.item_type,
        item_id=task.item_id,
        reason="review_completed",
        occurred_at=now,
    )

    locale = await user_locale(db, int(current_user.id))
    response = _to_task_item(task, wrong, chapter, locale)
    response.update(recall.feedback(locale), next_review_at=to_utc_iso(schedule.due_at), used_hint=body.used_hint)
    if chapter is not None:
        mastery_after = await get_chapter_mastery(db, int(current_user.id), chapter.id)
        response.update(
            chapter_mastery=mastery_after, chapter_mastery_level=mastery_after["estimate"],
            mastery_before=mastery_before["estimate"], mastery_after=mastery_after["estimate"],
            progress_before=mastery_before, progress_after=mastery_after,
        )
    else:
        response.update(mastery_status_before=wrong.mastery_status, mastery_status_after=wrong.mastery_status)
    return await finish_review_attempt(db, operation, response)


@router.post("/tasks/{task_id}/skip")
async def skip_review_task(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """明确跳过该项复测：标记 skipped 并归档，绝不再偷偷重排进明天。"""
    result = await db.execute(
        select(ReviewSchedule).where(
            ReviewSchedule.id == task_id,
            ReviewSchedule.user_id == current_user.id,
        )
    )
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="复习任务不存在")
    task.status = "skipped"
    task.is_archived = True
    await db.flush()
    return {"ok": True, "task_id": int(task.id), "status": "skipped"}


@router.delete("/tasks/{task_id}")
async def delete_review_task(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除复习任务"""
    result = await db.execute(
        select(ReviewSchedule).where(
            ReviewSchedule.id == task_id,
            ReviewSchedule.user_id == current_user.id,
        )
    )
    task = result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="复习任务不存在")
    task.is_archived = True
    await db.flush()
    return {"ok": True}


@router.post("/tasks/chapter/{chapter_id}/enqueue")
async def enqueue_chapter_review_task(
    chapter_id: int,
    body: ChapterEnqueueRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    chapter_result = await db.execute(
        select(Chapter).join(Material, Chapter.material_id == Material.id).where(
            Chapter.id == chapter_id, Material.user_id == current_user.id
        )
    )
    chapter = chapter_result.scalar_one_or_none()
    if not chapter:
        raise HTTPException(status_code=404, detail="章节不存在")

    task_result = await db.execute(
        select(ReviewSchedule).where(
            ReviewSchedule.item_type == "chapter",
            ReviewSchedule.item_id == chapter_id,
            ReviewSchedule.user_id == current_user.id,
        )
    )
    task = task_result.scalar_one_or_none()
    when = body.scheduled_date or utc_now_db()

    if not task:
        task, _ = await ensure_review_schedule(db,
            user_id=current_user.id,
            item_type="chapter",
            item_id=chapter_id,
            scheduled_date=when,
            interval_days=1,
            ease_factor=250,
            repetitions=0,
            status="pending",
        )
    else:
        task.scheduled_date = when
        task.status = "pending"

    await db.flush()
    await db.refresh(task)
    await db.refresh(chapter)
    task.is_archived = False
    await db.flush()
    await record_review_scheduled_event(
        db,
        int(current_user.id),
        entity_type="review_schedule",
        entity_id=int(task.id),
        due_at=task.scheduled_date or when,
        source="review_router",
        item_type=task.item_type,
        item_id=task.item_id,
        reason="manual_enqueue",
    )
    return _to_task_item(task, chapter=chapter, locale=await user_locale(db,int(current_user.id)))


# ============ 章节复习：题库核对或自评 ============

class _LegacyReviewSubmit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    attempt_id: UUID
    answers: list[dict]
    coach_action_attempt_id: str | None = Field(None, max_length=40)


class ReviewSubmitRequest(_LegacyReviewSubmit):
    review_token: str | None = Field(None, max_length=262144)


def _no_store(response: Response) -> None:
    response.headers['Cache-Control'] = 'no-store'


@router.get("/{task_id}/content", dependencies=[Depends(_no_store)])
async def get_review_content(
    task_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取复习内容：脉络定位条 + Step 1 脉络回忆提示 + Step 2 换情境变式题（支持错题与章节）"""
    # Get review task
    task_result = await db.execute(
        select(ReviewSchedule).where(
            ReviewSchedule.id == task_id,
            ReviewSchedule.user_id == current_user.id,
        )
    )
    task = task_result.scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="复习任务不存在")

    if task.item_type not in ("chapter", "question"):
        raise HTTPException(status_code=400, detail="暂不支持该任务类型")
    if task.is_archived or task.status != "pending":
        raise HTTPException(409, "复习计划已变更，请重新打开复习")

    try:
        return await build_two_step_variant_review(
            db,
            user_id=int(current_user.id),
            task=task,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc) or "复习关联内容不存在") from None


@router.post("/{task_id}/submit", dependencies=[Depends(_no_store)])
async def submit_review_answers(
    task_id: int,
    body: ReviewSubmitRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Only an intact bank snapshot can advance an interval automatically."""
    uid = int(current_user.id)
    path = f"/api/review/{task_id}/submit"
    if not body.review_token:
        # A queued pre-upgrade POST may read its receipt but cannot be regraded.
        legacy = _LegacyReviewSubmit.model_validate(body.model_dump(exclude={'review_token'}))
        replay = await replay_review_attempt(db, uid, path, legacy)
        if replay is not None:
            replay.headers['Cache-Control'] = 'no-store'
            return replay
        raise HTTPException(422, '缺少复习题目版本，请重新打开复习。')
    if not 1 <= len(body.answers) <= 3 or any(
        set(item) != {'question_id', 'answer'} or type(item['question_id']) is not int
        or not isinstance(item['answer'], str) or not item['answer'].strip()
        or '\x00' in item['answer'] or len(item['answer']) > 4000 for item in body.answers
    ):
        raise HTTPException(422, '请按题号完整作答，每题回答不超过 4000 字。')

    operation = await reserve_review_attempt(db, uid, path, body)
    if operation.replay is not None:
        operation.replay.headers['Cache-Control'] = 'no-store'
        return operation.replay
    task = await db.scalar(select(ReviewSchedule).where(ReviewSchedule.id == task_id,
        ReviewSchedule.user_id == uid).with_for_update().execution_options(populate_existing=True))
    if task is None:
        raise HTTPException(status_code=404, detail="复习任务已删除")
    if task.item_type != 'chapter' or task.status != 'pending' or task.is_archived:
        raise HTTPException(409, '复习计划已变更，请重新打开复习。')
    row = (await db.execute(select(Chapter, Material).options(load_only(Material.id, Material.content_hash, Material.file_hash))
        .join(Material).where(Chapter.id == task.item_id,
        Material.user_id == uid).with_for_update(read=True).execution_options(populate_existing=True))).first()
    if row is None:
        raise HTTPException(status_code=404, detail="章节已删除")
    chapter, material = row
    assessment = await assess_chapter_review(db, task, chapter, material, body.review_token,
                                             body.answers, str(body.attempt_id))
    if not assessment['schedule_updated']:
        return await finish_review_attempt(db, operation, assessment)
    quality = assessment['quality']
    # 更新复习调度（FSRS 优先，SM-2 兜底）
    now = utc_now_db()
    scheduled_for = task.scheduled_date or now
    schedule = apply_review(task, quality, now, due_attr="scheduled_date")
    task.completed_at = now
    task.status = "pending"

    # This assessment score remains in the completion event; only mapped
    # evidence may change concept state and the chapter projection.
    mastery_before = await get_chapter_mastery(db, uid, chapter.id)

    await db.flush()
    completed_event = await record_review_completed_event(
        db,
        int(uid),
        entity_type="review_schedule",
        entity_id=int(task.id),
        scheduled_for=scheduled_for,
        source="review_router",
        quality=quality,
        item_type=task.item_type,
        item_id=task.item_id,
        next_due_at=schedule.due_at,
        scheduler=schedule.algorithm,
        normalized_score=assessment['score'] / 100.0,
        occurred_at=now,
    )
    await _link_coach_review_attempt(
        db,
        int(uid),
        body.coach_action_attempt_id,
        completed_event,
    )
    await process_event_projection(
        db,
        user_id=int(uid),
        source_event_id=int(completed_event["id"]),
        max_attempts=settings.OUTBOX_WORKER_MAX_ATTEMPTS,
        retry_policy_version=settings.OUTBOX_WORKER_RETRY_POLICY_VERSION,
    )
    await record_review_scheduled_event(
        db,
        int(uid),
        entity_type="review_schedule",
        entity_id=int(task.id),
        due_at=schedule.due_at,
        source="review_router",
        item_type=task.item_type,
        item_id=task.item_id,
        reason="review_completed",
        occurred_at=now,
    )

    mastery_after = await get_chapter_mastery(db, uid, chapter.id)
    return await finish_review_attempt(db, operation, {
        "chapter_mastery": mastery_after,
        "mastery_before": mastery_before["estimate"],
        "mastery_after": mastery_after["estimate"],
        "progress_before": mastery_before, "progress_after": mastery_after,
        **assessment,
        "next_review_date": to_utc_iso(schedule.due_at),
    })


class ReviewSummaryItem(BaseModel):
    kind: str
    id: int
    title: str
    due_at: Optional[str]

class ReviewSummaryResponse(BaseModel):
    cards_due: int
    wrong_due: int
    tasks_due: int
    total_due: int
    items: list[ReviewSummaryItem]



def _calc_mastery_status(quality: int) -> str:
    if quality >= 4:
        return "mastered"
    if quality >= 2:
        return "partial"
    return "not_mastered"


@router.get("/summary", response_model=ReviewSummaryResponse)
async def get_review_summary(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """今日页分项到期：cards、wrong、tasks 三类计数 + 合并前 8 条。"""
    user_id = int(current_user.id)
    now = utc_now_db()
    
    # 1) AnkiCard 到期数
    cards_due_result = await db.execute(
        select(func.count(AnkiCard.id)).where(
            AnkiCard.user_id == user_id,
            AnkiCard.due_at <= now,
        )
    )
    cards_due = int(cards_due_result.scalar() or 0)
    
    # 2) WrongQuestion 到期数（未 mastered）
    wrong_due_result = await db.execute(
        select(func.count(WrongQuestion.id)).where(
            WrongQuestion.user_id == user_id,
            WrongQuestion.next_review_at <= now,
            WrongQuestion.mastery_status != "mastered",
        )
    )
    wrong_due = int(wrong_due_result.scalar() or 0)
    
    # 3) ReviewSchedule 到期数（仅 chapter 任务，question 已计入 wrong_due）
    tasks_due = int((await db.scalar(
        select(func.count(ReviewSchedule.id)).where(
            ReviewSchedule.user_id == user_id,
            ReviewSchedule.is_archived.is_(False),
            ReviewSchedule.status == "pending",
            ReviewSchedule.scheduled_date <= now,
            ReviewSchedule.item_type != "question",
        )
    )) or 0)
    
    # 4) 合并三类，按 due_at 升序取前 8 条
    items = []
    
    # AnkiCard
    card_result = await db.execute(
        select(AnkiCard).where(
            AnkiCard.user_id == user_id,
            AnkiCard.due_at <= now,
        ).order_by(AnkiCard.due_at.asc()).limit(8)
    )
    for card in card_result.scalars().all():
        items.append(ReviewSummaryItem(
            kind="card",
            id=card.id,
            title=card.front[:60],
            due_at=to_utc_iso(card.due_at) if card.due_at else None,
        ))
    
    # WrongQuestion
    wrong_result = await db.execute(
        select(WrongQuestion)
        .options(selectinload(WrongQuestion.question))
        .where(
            WrongQuestion.user_id == user_id,
            WrongQuestion.next_review_at <= now,
            WrongQuestion.mastery_status != "mastered",
        ).order_by(WrongQuestion.next_review_at.asc()).limit(8)
    )
    for wq in wrong_result.scalars().all():
        title = wq.question.content[:60] if wq.question else f"错题 #{wq.id}"
        items.append(ReviewSummaryItem(
            kind="wrong",
            id=wq.id,
            title=title,
            due_at=to_utc_iso(wq.next_review_at) if wq.next_review_at else None,
        ))
    
    # ReviewSchedule (tasks)
    task_result = await db.execute(
        select(ReviewSchedule)
        .where(
            ReviewSchedule.user_id == user_id,
            ReviewSchedule.is_archived.is_(False),
            ReviewSchedule.status == "pending",
            ReviewSchedule.scheduled_date <= now,
            ReviewSchedule.item_type != "question",
        ).order_by(ReviewSchedule.scheduled_date.asc()).limit(8)
    )
    tasks = list(task_result.scalars().all())
    # Batch load chapters for task items
    chapter_item_ids = [t.item_id for t in tasks if t.item_type == "chapter"]
    ch_map = {}
    if chapter_item_ids:
        ch_result = await db.execute(
            select(Chapter)
            .join(Material, Chapter.material_id == Material.id)
            .where(Chapter.id.in_(chapter_item_ids), Material.user_id == user_id)
        )
        ch_map = {c.id: c for c in ch_result.scalars().all()}
    
    for task in tasks:
        if task.item_type == "chapter":
            chapter = ch_map.get(task.item_id)
            title = chapter.title[:60] if chapter else f"章节复习 #{task.item_id}"
        else:
            title = f"复习任务 #{task.item_id}"
        items.append(ReviewSummaryItem(
            kind="task",
            id=task.id,
            title=title,
            due_at=to_utc_iso(task.scheduled_date) if task.scheduled_date else None,
        ))
    
    # 排序并截断
    items.sort(key=lambda x: x.due_at or "")
    items = items[:8]
    
    return ReviewSummaryResponse(
        cards_due=cards_due,
        wrong_due=wrong_due,
        tasks_due=tasks_due,
        total_due=cards_due + wrong_due + tasks_due,
        items=items,
    )

