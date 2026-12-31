"""Anki 风格记忆卡路由"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.ai.structured import ensure_complete_response, parse_structured_json
from app.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.i18n import language_instruction, user_locale
from app.models.anki import AnkiCard
from app.models.highlight import MaterialHighlight
from app.models.sync import SyncReceipt
from app.models.user import User
from app.services.learning_event_service import (
    record_review_completed_event,
    record_review_scheduled_event,
)
from app.services.projection_outbox_service import process_event_projection
from app.services.review_attempts import (
    claim_page_review, complete_page_claim, reserve_review_attempt, finish_review_attempt,
)
from app.services.review_scheduler import apply_review
from app.services.review_auto_tag_service import (
    backfill_unclassified_anki_cards,
    classify_anki_card,
    join_tags,
    normalize_category,
    normalize_tag_list,
    sanitize_anki_tags_for_display,
    schedule_anki_auto_tag,
)
from app.utils.mutation_lock import lock_user_mutation
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.sync import begin_idempotent_operation, complete_idempotent_operation, flush_sync_mutation, require_matching_version
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db


router = APIRouter()


class AnkiCardCreate(BaseModel):
    front: str = Field(..., min_length=1)
    back: str = Field(..., min_length=1)
    category: Optional[str] = None
    tags: Optional[str] = None
    note: Optional[str] = None
    highlight_id: Optional[int] = None
    wrong_question_id: int | None = Field(None, ge=1, le=2147483647)


class AnkiCardReview(BaseModel):
    attempt_id: UUID
    quality: int = Field(..., ge=0, le=5)
    expected_version: Optional[int] = Field(None, ge=1)
    expected_due_at: datetime | None = None
    reviewed_at: Optional[datetime] = None


class AnkiCardUpdate(BaseModel):
    front: Optional[str] = Field(None, min_length=1)
    back: Optional[str] = Field(None, min_length=1)
    category: Optional[str] = None
    tags: Optional[str] = None
    note: Optional[str] = None


class AnkiAIGenerateRequest(BaseModel):
    topic: str = Field(..., pattern=r"\S")
    source_text: Optional[str] = None
    count: int = Field(5, strict=True, ge=1, le=20)
    tags: Optional[str] = None
    avoid_fronts: list[Annotated[str, Field(max_length=1500)]] = Field(default_factory=list, max_length=20)


class AnkiCSVImportRequest(BaseModel):
    csv_text: str = Field(..., min_length=1)


class AnkiCardRetractRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=240)


def _to_item(card: AnkiCard) -> dict:
    clean_category = normalize_category(card.category)
    clean_tags = sanitize_anki_tags_for_display(card.tags, clean_category)
    return {
        "id": card.id,
        "front": card.front,
        "back": card.back,
        "source": card.source,
        "category": clean_category,
        "tags": clean_tags,
        "tags_source": card.tags_source or "auto",
        "ai_classified_at": to_utc_iso(card.ai_classified_at) if card.ai_classified_at else None,
        "note": card.note,
        "chapter_id": card.chapter_id,
        "concept_id": card.concept_id,
        "source_conversation_id": card.source_conversation_id,
        "evidence_message_ids": list(card.evidence_message_ids or []),
        "distill_tier": card.distill_tier,
        "retracted_at": to_utc_iso(card.retracted_at) if card.retracted_at else None,
        "due_at": to_utc_iso(card.due_at) if card.due_at else None,
        "interval_days": card.interval_days,
        "ease_factor": card.ease_factor,
        "repetitions": card.repetitions,
        "last_quality": card.last_quality,
        "stability": card.stability,
        "difficulty": card.difficulty,
        "created_at": to_utc_iso(card.created_at) if card.created_at else None,
        "updated_at": to_utc_iso(card.updated_at) if card.updated_at else None,
        "sync_version": card.sync_version,
        "source_ref": card.source_ref,
        "chapter_id": card.chapter_id,
    }


@router.get("/cards")
async def list_cards(
    scope: str = Query("due", pattern="^(due|all)$"),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    after_id: Optional[int] = Query(None, ge=0),
):
    query = select(AnkiCard).where(
        AnkiCard.user_id == current_user.id,
        AnkiCard.retracted_at.is_(None),
    )
    if scope == "due":
        query = query.where(AnkiCard.due_at <= utc_now_db())

    if isinstance(after_id, int):
        query = query.where(AnkiCard.id > after_id).order_by(AnkiCard.id.asc())
    else:
        query = query.order_by(AnkiCard.due_at.asc(), AnkiCard.id.asc())
    query = query.limit(limit)
    result = await db.execute(query)
    cards = list(result.scalars().all())
    return [_to_item(card) for card in cards]


@router.post("/cards")
async def create_card(
    body: AnkiCardCreate,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    operation = await begin_idempotent_operation(
        db, user_id=int(current_user.id), idempotency_key=idempotency_key,
        method="POST", path="/api/anki/cards", body=body.model_dump(
            exclude={"wrong_question_id"} if body.wrong_question_id is None else set()),
    )
    if operation.replay is not None:
        return operation.replay

    # 处理 highlight_id：验证所有权并构造 source_ref
    source_ref = None
    chapter_id = None
    if body.highlight_id is not None:
        highlight = await db.scalar(
            select(MaterialHighlight).where(
                MaterialHighlight.id == body.highlight_id,
                MaterialHighlight.user_id == current_user.id,
            )
        )
        if highlight is None:
            raise HTTPException(status_code=404, detail="高亮不存在或无权访问")

        # 构造来源快照（只快照不读取正文全文）
        locator = highlight.locator
        # 尝试判断 locator 是否为 JSON 字符串，保持可序列化
        try:
            import json
            json.loads(locator) if locator else None
            locator_value = locator
        except (json.JSONDecodeError, TypeError):
            locator_value = locator

        source_ref = {
            "type": "highlight",
            "highlight_id": highlight.id,
            "material_id": highlight.material_id,
            "chapter_id": highlight.chapter_id,
            "quote": highlight.quote,
            "start_offset": highlight.start_offset,
            "end_offset": highlight.end_offset,
            "locator": locator_value,
            "note": highlight.note,
        }
        chapter_id = highlight.chapter_id

    manual_category = normalize_category(body.category)
    manual_tags = join_tags(
        normalize_tag_list(body.tags, max_tags=5, exclude_category=manual_category, drop_noise=False),
        exclude_category=manual_category,
        drop_noise=False,
    )
    has_manual_classification = bool(manual_tags or manual_category)
    card = AnkiCard(
        user_id=current_user.id,
        front=body.front.strip(),
        back=body.back.strip(),
        source="manual",
        category=manual_category,
        tags=manual_tags,
        tags_source="manual" if has_manual_classification else "auto",
        note=(body.note or "").strip() or None,
        due_at=utc_now_db(),
        interval_days=1,
        ease_factor=250,
        repetitions=0,
        chapter_id=chapter_id,
        source_ref=source_ref,
    )
    binding = None
    if body.wrong_question_id:
        from app.services.card_origin import resolve_bank_card
        binding = await resolve_bank_card(db, int(current_user.id), body.wrong_question_id, card)
    db.add(card)
    await db.flush()
    await db.refresh(card)
    if binding:
        from app.services.review_equivalence import pin_question_card
        await pin_question_card(db, int(current_user.id), card_id=card.id, **binding)
    await record_review_scheduled_event(
        db,
        int(current_user.id),
        entity_type="anki_card",
        entity_id=int(card.id),
        due_at=card.due_at or utc_now_db(),
        source="anki_router",
        item_type="anki_card",
        item_id=int(card.id),
        reason="card_created",
    )
    item = _to_item(card)
    await complete_idempotent_operation(db, operation, item)
    if not has_manual_classification:
        schedule_anki_auto_tag(int(card.id), int(current_user.id))
    return item


@router.put("/cards/{card_id}")
async def update_card(
    card_id: int,
    body: AnkiCardUpdate,
    if_match: Optional[str] = Header(None, alias="If-Match"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    operation = await begin_idempotent_operation(
        db, user_id=int(current_user.id), idempotency_key=idempotency_key,
        method="PUT", path=f"/api/anki/cards/{card_id}", body=body.dict(exclude_unset=True), if_match=if_match,
    )
    if operation.replay is not None:
        return operation.replay
    card = await db.scalar(select(AnkiCard).where(AnkiCard.id == card_id, AnkiCard.user_id == current_user.id))
    if card is None:
        raise HTTPException(status_code=404, detail="卡片不存在")
    require_matching_version(card.sync_version, if_match)
    updates = body.dict(exclude_unset=True)
    classification_changed = False
    for field, value in updates.items():
        if field in {"front", "back"}:
            if value is None or not value.strip():
                raise HTTPException(status_code=400, detail="卡片正反面内容不能为空")
            value = value.strip()
        elif field == "category":
            value = normalize_category(value)
            if value != card.category:
                classification_changed = True
        elif field == "tags":
            effective_cat = updates.get("category") if "category" in updates else card.category
            norm_cat = normalize_category(effective_cat)
            value = join_tags(
                normalize_tag_list(value, max_tags=5, exclude_category=norm_cat, drop_noise=False),
                exclude_category=norm_cat,
                drop_noise=False,
            )
            if value != card.tags:
                classification_changed = True
        setattr(card, field, value)
    if classification_changed:
        card.tags_source = "manual"
    await flush_sync_mutation(db)
    await db.refresh(card)
    item = _to_item(card)
    await complete_idempotent_operation(db, operation, item)
    return item


@router.post("/cards/auto-tag-unclassified")
async def auto_tag_unclassified_cards(
    limit: int = Query(25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await backfill_unclassified_anki_cards(db, int(current_user.id), limit=limit)
    await flush_sync_mutation(db)
    for card in result["cards"]:
        await db.refresh(card)
    return {
        "processed": result["processed"],
        "updated": result["updated"],
        "cards": [_to_item(card) for card in result["cards"]],
    }


@router.post("/cards/{card_id}/auto-tag")
async def auto_tag_single_card(
    card_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    card = await db.scalar(select(AnkiCard).where(AnkiCard.id == card_id, AnkiCard.user_id == current_user.id))
    if card is None:
        raise HTTPException(status_code=404, detail="卡片不存在")
    await classify_anki_card(db, int(current_user.id), card, force=True, allow_llm=True)
    await flush_sync_mutation(db)
    await db.refresh(card)
    return _to_item(card)


@router.delete("/cards/{card_id}")
async def delete_card(
    card_id: int,
    if_match: Optional[str] = Header(None, alias="If-Match"),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    operation = await begin_idempotent_operation(
        db, user_id=int(current_user.id), idempotency_key=idempotency_key,
        method="DELETE", path=f"/api/anki/cards/{card_id}", body={}, if_match=if_match,
    )
    if operation.replay is not None:
        return operation.replay
    card = await db.scalar(select(AnkiCard).where(AnkiCard.id == card_id, AnkiCard.user_id == current_user.id))
    if card is None:
        raise HTTPException(status_code=404, detail="卡片不存在")
    require_matching_version(card.sync_version, if_match)
    await db.delete(card)
    await flush_sync_mutation(db)
    item = {"ok": True}
    await complete_idempotent_operation(db, operation, item)
    return item


@router.post("/cards/{card_id}/retract")
async def retract_card(
    card_id: int,
    body: Optional[AnkiCardRetractRequest] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """将误判卡片移出复习队列，并保留撤回记录防止后续重复沉淀。"""
    card = await db.scalar(
        select(AnkiCard).where(AnkiCard.id == card_id, AnkiCard.user_id == current_user.id)
    )
    if card is None:
        raise HTTPException(status_code=404, detail="卡片不存在")
    if card.retracted_at is None:
        card.retracted_at = utc_now_db()
        reason = (body.reason.strip() if body and body.reason else "")
        suffix = f"[用户标记误判并移出: {reason}]" if reason else "[用户标记误判并移出]"
        card.note = f"{card.note}\n{suffix}".strip() if card.note else suffix
        await flush_sync_mutation(db)
        await db.refresh(card)
    return {"ok": True, "card": _to_item(card)}


@router.post("/cards/{card_id}/review")
async def review_card(
    card_id: int,
    body: AnkiCardReview,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    operation = await reserve_review_attempt(db, int(current_user.id), f"/api/anki/cards/{card_id}/review", body)
    if operation.replay is not None:
        return operation.replay
    result = await db.execute(select(AnkiCard).execution_options(populate_existing=True).where(AnkiCard.id == card_id, AnkiCard.user_id == current_user.id))
    card = result.scalar_one_or_none()
    if not card or card.retracted_at is not None:
        raise HTTPException(status_code=404, detail="卡片不存在")

    if body.expected_version is not None:
        require_matching_version(card.sync_version, str(body.expected_version))
    now = to_db_utc(body.reviewed_at) if body.reviewed_at else utc_now_db()
    if now > utc_now_db() + timedelta(minutes=5):
        raise HTTPException(status_code=422, detail="复习时间不能晚于当前时间")
    if card.last_review_at and now < to_db_utc(card.last_review_at):
        raise HTTPException(status_code=409, detail={"code": "SYNC_CONFLICT", "message": "其他设备已提交较新的复习，请核对后处理"})
    scheduled_for = card.due_at or now
    claim = await claim_page_review(db, int(current_user.id), "anki_card", card.id, scheduled_for, body, now)
    if claim and not claim["claimed"]:
        return await finish_review_attempt(db, operation, {
            **_to_item(card), "already_scheduled": True, "schedule_updated": False,
            "review_event_id": claim["receipt"].get("review_event_id"),
        })
    schedule = apply_review(card, body.quality, now, due_attr="due_at")

    await flush_sync_mutation(db)
    await db.refresh(card)
    completed_event = await record_review_completed_event(
        db,
        int(current_user.id),
        entity_type="anki_card",
        entity_id=int(card.id),
        scheduled_for=scheduled_for,
        source="anki_router",
        quality=body.quality,
        verification="self_rated",
        item_type="anki_card",
        item_id=int(card.id),
        next_due_at=schedule.due_at,
        scheduler=schedule.algorithm,
        occurred_at=now,
    )
    await complete_page_claim(db, int(current_user.id), claim, completed_event, schedule)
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
        entity_type="anki_card",
        entity_id=int(card.id),
        due_at=schedule.due_at,
        source="anki_router",
        item_type="anki_card",
        item_id=int(card.id),
        reason="review_completed",
        occurred_at=now,
    )
    return await finish_review_attempt(db, operation, _to_item(card))


def _card_key(text: str) -> str:
    return " ".join(text.replace("\u200b", "").replace("\ufeff", "").casefold().split())


def _generated_candidates(raw: str, avoid_fronts: list[str]) -> dict[str, tuple[str, str]]:
    try:
        parsed = parse_structured_json(raw)
        if not isinstance(parsed, list):
            raise ValueError("Expected a card array")
    except ValueError:
        raise HTTPException(status_code=502, detail="AI 返回的卡片格式有误，请重试。") from None

    excluded = {_card_key(front) for front in avoid_fronts}
    candidates = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        front, back = item.get("front"), item.get("back")
        if not isinstance(front, str) or not isinstance(back, str):
            continue
        front, back = front.strip(), back.strip()
        if len(front) > 1500 or len(back) > 6000 or "\x00" in front or "\x00" in back:
            continue
        key, answer = _card_key(front), _card_key(back)
        if not key or not answer or key == answer or key in excluded or (key, answer) == ("问题", "答案"):
            continue
        candidates.setdefault(key, (front, back))
    return candidates


@router.post("/cards/ai-generate")
async def ai_generate_cards(
    body: AnkiAIGenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
):
    user_id = int(current_user.id)
    receipt_args = dict(
        user_id=user_id, idempotency_key=str(idempotency_key) if idempotency_key else None,
        method="POST", path="/api/anki/cards/ai-generate", body=body.model_dump(),
    )
    # Recover a lost response before asking the model again. Reserve new keys only
    # in the write transaction below, where concurrent responses also converge.
    if idempotency_key and await db.scalar(select(SyncReceipt.id).where(
        SyncReceipt.user_id == user_id, SyncReceipt.idempotency_key == str(idempotency_key),
    )):
        operation = await begin_idempotent_operation(db, **receipt_args)
        if operation.replay is not None:
            return operation.replay

    source_text = (body.source_text or "").strip()
    distilled_hint = ""
    try:
        from app.services.material_distillation_service import get_distilled_boundaries_for_topic
        distilled_hint = await get_distilled_boundaries_for_topic(
            db, user_id, f"{body.topic.strip()}\n{source_text[:1500]}", limit=4,
        )
    except Exception:
        distilled_hint = ""
    distilled_block = (
        "\n" + wrap_untrusted_context("已蒸馏高区分度边界与反例参考", distilled_hint, source=f"anki_distill:{user_id}")
        if distilled_hint else ""
    )
    prompt = (
        "你是一名学习卡片助手。请根据主题和素材，生成适合记忆复习的问答卡片。\n"
        "每张卡只考一件事，有素材时以素材为准；若提供了已蒸馏的前提边界、常见误推或反例，优先围绕这些高区分度陷阱出卡（避免空洞名词解释）。"
        "只生成有可靠答案的新问题，避免重复已有问题。不足时可以少给，无法确定答案时返回空数组。\n"
        + wrap_untrusted_context(
            "卡片素材",
            (
                f"主题: {body.topic.strip()}\n"
                f"素材:\n{source_text if source_text else '（无素材，基于主题生成）'}\n"
                f"已有问题: {json.dumps(body.avoid_fronts, ensure_ascii=False)}"
            ),
            source=f"anki_generate:{user_id}",
        )
        + distilled_block
        + f"\n数量: {body.count}"
        "\n输出要求：只输出 JSON 数组，正反面均为非空字符串，不要额外解释。"
        '\n格式：[{"front":"问题","back":"答案"}]'
    )
    language = language_instruction(await user_locale(db, user_id))
    try:
        provider = await AIProviderFactory.create_provider(db=db, user_id=user_id)
    except ValueError:
        raise HTTPException(status_code=503, detail="AI 服务暂时不可用，请检查模型配置后重试") from None
    try:
        await db.rollback()  # Release the read transaction before the model call.
        raw = await provider.chat(
            messages=[{"role": "user", "content": prompt}], system_prompt=language, temperature=0.6,
        )
        ensure_complete_response(provider)
    except Exception:
        raise HTTPException(status_code=503, detail="请稍后重试。若问题持续，请在 AI 设置中测试连接。") from None
    finally:
        await close_provider_safely(provider)

    candidates = _generated_candidates(raw, body.avoid_fronts)
    operation = await begin_idempotent_operation(db, **receipt_args)
    if operation.replay is not None:
        return operation.replay
    if candidates:
        # Include manually edited and retracted cards. Never send the deck to AI.
        await lock_user_mutation(db, user_id)
        for existing in await db.scalars(select(AnkiCard.front).where(AnkiCard.user_id == user_id)):
            candidates.pop(_card_key(existing), None)

    gen_category = normalize_category(body.topic)
    manual_gen_tags = join_tags(
        normalize_tag_list(body.tags, max_tags=5, exclude_category=gen_category, drop_noise=False),
        exclude_category=gen_category,
        drop_noise=False,
    )
    created = []
    for front, back in candidates.values():
        if len(created) == body.count:
            break
        card = AnkiCard(
            user_id=user_id,
            front=front,
            back=back,
            source="ai",
            category=gen_category,
            tags=manual_gen_tags,
            tags_source="manual" if manual_gen_tags else "auto",
            due_at=utc_now_db(),
            interval_days=1,
            ease_factor=250,
            repetitions=0,
        )
        db.add(card)
        created.append(card)

    await db.flush()
    for card in created:
        await db.refresh(card)
        await record_review_scheduled_event(
            db,
            user_id,
            entity_type="anki_card",
            entity_id=int(card.id),
            due_at=card.due_at or utc_now_db(),
            source="anki_router",
            item_type="anki_card",
            item_id=int(card.id),
            reason="ai_card_created",
        )

    result = {
        "status": "complete" if len(created) == body.count else "partial" if created else "empty",
        "requested": body.count,
        "created": len(created),
        "remaining": body.count - len(created),
        "cards": [_to_item(card) for card in created],
    }
    await complete_idempotent_operation(db, operation, result)
    await db.commit()
    for item in result["cards"]:
        if item["tags_source"] != "manual":
            schedule_anki_auto_tag(item["id"], user_id)
    return result


@router.get("/queue")
async def get_anki_queue(
    new_limit: int = Query(20, ge=1, le=200),
    review_limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    now = utc_now_db()

    review_result = await db.execute(
        select(AnkiCard)
        .where(
            AnkiCard.user_id == current_user.id,
            AnkiCard.retracted_at.is_(None),
            AnkiCard.due_at <= now,
            AnkiCard.last_quality.is_not(None),
        )
        .order_by(AnkiCard.due_at.asc(), AnkiCard.id.asc())
        .limit(review_limit)
    )
    review_cards = list(review_result.scalars().all())

    new_result = await db.execute(
        select(AnkiCard)
        .where(
            AnkiCard.user_id == current_user.id,
            AnkiCard.retracted_at.is_(None),
            AnkiCard.last_quality.is_(None),
        )
        .order_by(AnkiCard.created_at.asc(), AnkiCard.id.asc())
        .limit(new_limit)
    )
    new_cards = list(new_result.scalars().all())

    return {
        "new_cards": [_to_item(card) for card in new_cards],
        "review_cards": [_to_item(card) for card in review_cards],
    }


@router.get("/cards/export")
async def export_cards_csv(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(AnkiCard)
        .where(AnkiCard.user_id == current_user.id, AnkiCard.retracted_at.is_(None))
        .order_by(AnkiCard.created_at.asc(), AnkiCard.id.asc())
        .limit(5000)
    )
    cards = list(result.scalars().all())

    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=[
            "front",
            "back",
            "tags",
            "note",
            "source",
            "due_at",
            "interval_days",
            "ease_factor",
            "repetitions",
            "last_quality",
        ],
    )
    writer.writeheader()
    for card in cards:
        writer.writerow(
            {
                "front": card.front,
                "back": card.back,
                "tags": card.tags or "",
                "note": card.note or "",
                "source": card.source or "manual",
                "due_at": to_utc_iso(card.due_at) if card.due_at else "",
                "interval_days": card.interval_days or 1,
                "ease_factor": card.ease_factor or 250,
                "repetitions": card.repetitions or 0,
                "last_quality": card.last_quality if card.last_quality is not None else "",
            }
        )

    return {
        "filename": f"anki_cards_{utc_now_db().strftime('%Y%m%d_%H%M%S')}.csv",
        "csv": output.getvalue(),
        "count": len(cards),
    }


@router.post("/cards/import")
async def import_cards_csv(
    body: AnkiCSVImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    text = (body.csv_text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="CSV 内容不能为空")

    reader = csv.DictReader(io.StringIO(text))
    created = 0
    skipped = 0
    created_cards: list[AnkiCard] = []

    for row in reader:
        front = str(row.get("front", "")).strip()
        back = str(row.get("back", "")).strip()
        if not front or not back:
            skipped += 1
            continue

        due_at_str = str(row.get("due_at", "")).strip()
        due_at = None
        if due_at_str:
            try:
                due_at = datetime.fromisoformat(due_at_str)
            except ValueError:
                due_at = None

        try:
            interval_days = max(1, int(str(row.get("interval_days", "1") or "1")))
        except ValueError:
            interval_days = 1

        try:
            ease_factor = max(130, int(str(row.get("ease_factor", "250") or "250")))
        except ValueError:
            ease_factor = 250

        try:
            repetitions = max(0, int(str(row.get("repetitions", "0") or "0")))
        except ValueError:
            repetitions = 0

        last_quality_raw = str(row.get("last_quality", "")).strip()
        last_quality = None
        if last_quality_raw:
            try:
                last_quality = min(5, max(0, int(last_quality_raw)))
            except ValueError:
                last_quality = None

        imported_category = normalize_category(row.get("category"))
        imported_tags = join_tags(
            normalize_tag_list(row.get("tags"), max_tags=5, exclude_category=imported_category, drop_noise=False),
            exclude_category=imported_category,
            drop_noise=False,
        )
        card = AnkiCard(
            user_id=current_user.id,
            front=front,
            back=back,
            source=str(row.get("source", "manual") or "manual")[:20],
            category=imported_category,
            tags=imported_tags,
            tags_source="manual" if (imported_tags or imported_category) else "auto",
            note=str(row.get("note", "") or "").strip() or None,
            due_at=due_at or utc_now_db(),
            interval_days=interval_days,
            ease_factor=ease_factor,
            repetitions=repetitions,
            last_quality=last_quality,
        )
        db.add(card)
        created_cards.append(card)
        created += 1

    await db.flush()
    for card in created_cards:
        await record_review_scheduled_event(
            db,
            int(current_user.id),
            entity_type="anki_card",
            entity_id=int(card.id),
            due_at=card.due_at or utc_now_db(),
            source="anki_router",
            item_type="anki_card",
            item_id=int(card.id),
            reason="card_imported",
        )
        if card.tags_source != "manual":
            schedule_anki_auto_tag(int(card.id), int(current_user.id))
    return {"created": created, "skipped": skipped}
