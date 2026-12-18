"""教练服务：读状态、SSE 生成、落库、UTC+8 今日算力。"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.i18n import language_instruction, user_locale
from app.models.anki import AnkiCard
from app.models.lesson_tutor import LessonTutorTurn
from app.models.material import Chapter
from app.schemas.lesson import (
    LessonTutorActionIn,
    LessonTutorOut,
    LessonTutorTurnOut,
)
from app.services import lesson_wrapup_service
from app.services.learning_roadmap_templates import matches_pilot_material
from app.services.lesson_tutor_ai import (
    evaluate_tutor_answer,
    generate_tutor_deep_explain,
    generate_tutor_hint,
    generate_tutor_question,
)
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
TOTAL_STEPS = 3
ERROR_MESSAGE = "教练暂时没接上，请稍后再试"


# ---- 时间 / 今日算力（东八区零点清零） ----------------------------------

def today_cst(now: datetime | None = None) -> date:
    reference = now or utc_now_db()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    return reference.astimezone(CST).date()


def today_cst_bounds_utc_db(now: datetime | None = None) -> tuple[datetime, datetime]:
    reference = now or utc_now_db()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    local_date = reference.astimezone(CST).date()
    start_cst = datetime(local_date.year, local_date.month, local_date.day, tzinfo=CST)
    end_cst = start_cst + timedelta(days=1)
    start_utc = start_cst.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_cst.astimezone(timezone.utc).replace(tzinfo=None)
    return start_utc, end_utc


async def today_tokens_for_user(
    db: AsyncSession, user_id: int, *, now: datetime | None = None
) -> int:
    start, end = today_cst_bounds_utc_db(now)
    total = await db.scalar(
        select(func.coalesce(func.sum(LessonTutorTurn.tokens_used), 0)).where(
            LessonTutorTurn.user_id == user_id,
            LessonTutorTurn.created_at >= start,
            LessonTutorTurn.created_at < end,
        )
    )
    return int(total or 0)


# ---- 内部辅助 -------------------------------------------------------------

def _turn_out(row: LessonTutorTurn) -> LessonTutorTurnOut:
    return LessonTutorTurnOut(
        id=int(row.id),
        role=str(row.role),
        kind=str(row.kind),
        content=str(row.content),
        verdict=row.verdict,
        step=int(row.step),
        tokens_used=int(row.tokens_used or 0),
        model=str(row.model or ""),
        created_at=row.created_at,
    )


def _turn_to_dict(row: LessonTutorTurn) -> dict:
    out = _turn_out(row)
    return {
        "id": out.id,
        "role": out.role,
        "kind": out.kind,
        "content": out.content,
        "verdict": out.verdict,
        "step": out.step,
        "tokens_used": out.tokens_used,
        "model": out.model,
        "created_at": to_utc_iso(out.created_at) if out.created_at else None,
    }


def _compute_status(turns: list[LessonTutorTurn]) -> str:
    """根据 turns 推导 status：idle / awaiting_answer / completed"""
    if not turns:
        return "idle"
    last = turns[-1]
    if last.kind == "feedback" and last.verdict == "pass" and int(last.step) == TOTAL_STEPS:
        return "completed"
    return "awaiting_answer"


def _current_step(turns: list[LessonTutorTurn]) -> int:
    """取最后一条 turn 的 step，无 turns 则 1"""
    if not turns:
        return 1
    return int(turns[-1].step)


def _current_question(turns: list[LessonTutorTurn]) -> str | None:
    """找最后一条 kind=question 的 content，没有则 None"""
    for row in reversed(turns):
        if row.kind == "question":
            return str(row.content)
    return None


def _has_pending_question(turns: list[LessonTutorTurn]) -> bool:
    """是否有待回答的问题（最后一条 question 之后没有 answer）"""
    if not turns:
        return False
    last_q_idx = -1
    for i, row in enumerate(turns):
        if row.kind == "question":
            last_q_idx = i
    if last_q_idx == -1:
        return False
    # 检查最后一条 question 之后是否有 answer
    for row in turns[last_q_idx + 1:]:
        if row.kind == "answer":
            return False
    return True


def _key_point_for_step(key_points: list[str], step: int) -> str:
    """取当前 step 对应的核心要点；越界时回退到第一条。"""
    clean = [str(item).strip() for item in (key_points or []) if str(item).strip()]
    if not clean:
        return ""
    index = step - 1
    if 0 <= index < len(clean):
        return clean[index]
    return clean[0]


def _review_card_fields(
    current_q: str | None,
    feedback: str,
    step: int,
    key_points: list[str],
) -> tuple[str, str]:
    """构造复习卡 front/back（front <= 500，back <= 2000）。"""
    key_point = _key_point_for_step(key_points, step)
    question_text = (current_q or "").strip()
    if question_text:
        front = question_text[:500]
    else:
        front = f"第{step}步复习：{key_point[:80]}"

    back = (feedback or "").strip()
    if key_point:
        back = f"{back}\n\n核心点：{key_point}" if back else f"核心点：{key_point}"
    return front, back[:2000]


async def _maybe_create_review_card(
    db: AsyncSession,
    *,
    user_id: int,
    chapter_id: int,
    current_q: str | None,
    feedback: str,
    step: int,
    key_points: list[str],
) -> None:
    """partial/fail 时把薄弱题落成一张复习卡；同 user 同 front 未删除则跳过。"""
    front, back = _review_card_fields(current_q, feedback, step, key_points)
    if not front or not back:
        return
    existing = await db.scalar(
        select(AnkiCard.id)
        .where(
            AnkiCard.user_id == user_id,
            AnkiCard.front == front,
            AnkiCard.retracted_at.is_(None),
        )
        .limit(1)
    )
    if existing is not None:
        return
    db.add(
        AnkiCard(
            user_id=user_id,
            front=front,
            back=back,
            source="lesson",
            tags=f"chapter:{chapter_id},lesson_tutor",
            tags_source="auto",
            chapter_id=chapter_id,
            due_at=utc_now_db(),
            interval_days=1,
            ease_factor=250,
            repetitions=0,
        )
    )


# ---- GET 接口 -------------------------------------------------------------

async def get_tutor_state(
    db: AsyncSession, user_id: int, chapter_id: int, *, now: datetime | None = None
) -> LessonTutorOut:
    chapter, _material = await lesson_wrapup_service.owned_chapter(db, user_id, chapter_id)
    pack = None
    if chapter.lesson_json:
        from app.schemas.lesson import LessonPack
        pack = LessonPack.model_validate(chapter.lesson_json)

    rows = list(
        (
            await db.scalars(
                select(LessonTutorTurn)
                .where(
                    LessonTutorTurn.user_id == user_id,
                    LessonTutorTurn.chapter_id == chapter_id,
                )
                .order_by(LessonTutorTurn.id.asc())
            )
        ).all()
    )
    turns = [_turn_out(row) for row in rows]
    status = _compute_status(rows)
    step = _current_step(rows)
    question = _current_question(rows) if status == "awaiting_answer" else None
    reference = now or utc_now_db()
    return LessonTutorOut(
        chapter_id=chapter_id,
        status=status,
        step=step,
        total_steps=TOTAL_STEPS,
        question=question,
        turns=turns,
        today_tokens=await today_tokens_for_user(db, user_id, now=reference),
        today=today_cst(reference).isoformat(),
    )


# ---- SSE 生成 -------------------------------------------------------------

def _sse(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


async def stream_tutor(
    db: AsyncSession,
    user_id: int,
    chapter_id: int,
    material_id: int,
    action: LessonTutorActionIn,
) -> AsyncIterator[str]:
    # 权限检查
    chapter, _material = await lesson_wrapup_service.owned_chapter(db, user_id, chapter_id)

    # 读取 lesson pack（用于 key_points 等）
    pack = None
    if chapter.lesson_json:
        from app.schemas.lesson import LessonPack
        pack = LessonPack.model_validate(chapter.lesson_json)

    # 读取现有 turns
    rows = list(
        (
            await db.scalars(
                select(LessonTutorTurn)
                .where(
                    LessonTutorTurn.user_id == user_id,
                    LessonTutorTurn.chapter_id == chapter_id,
                )
                .order_by(LessonTutorTurn.id.asc())
            )
        ).all()
    )

    # 统一上下文构建
    excerpt = ""
    if chapter.content:
        # 苏格拉底出题/评估仍只取前 6000 字；深度讲解按 12000 字使用全文。
        excerpt = chapter.content[:12000]

    key_points = pack.key_points if pack else [
        "核心机制 1：待补充",
        "核心机制 2：待补充",
        "核心机制 3：待补充",
    ]
    terms = [t.model_dump() for t in pack.terms] if pack else []
    summary = pack.summary if pack else "本章小结待补充"
    objective = pack.objective if pack else "本章目标待补充"

    base_context = {
        "chapter_title": chapter.title,
        "objective": objective,
        "key_points": key_points,
        "terms": terms,
        "summary": summary,
        "excerpt": excerpt,
        "total_steps": TOTAL_STEPS,
        "pilot_retry": matches_pilot_material(getattr(_material, "title", "")),
    }

    # 历史最近 8 条
    history = [
        {
            "role": row.role,
            "kind": row.kind,
            "content": row.content,
            "step": row.step,
        }
        for row in rows[-8:]
    ]

    provider = None
    try:
        # ========== ACTION: start ==========
        if action.action == "start":
            status = _compute_status(rows)
            if status != "idle":
                # 幂等：已有会话，直接返回当前状态
                yield _sse({"event": "result", "state": (await get_tutor_state(db, user_id, chapter_id)).model_dump(mode="json")})
                return

            # 发 thinking
            yield _sse({"event": "stage", "stage": "thinking"})

            # AI 调用前 commit 结束读事务
            await db.commit()

            provider = await AIProviderFactory.create_provider(
                db=db, scenario="review", user_id=user_id
            )
            language = language_instruction(await user_locale(db, user_id))
            clearer = getattr(provider, "clear_last_usage", None)
            if callable(clearer):
                clearer()

            try:
                # 生成第 1 步 explain + question
                context = {**base_context, "step": 1, "history": history}
                payload = await generate_tutor_question(provider, context, language)
                tokens_used = _provider_tokens(provider)
                model_name = _model_name(provider)

                # 写库
                await lock_user_mutation(db, user_id)
                # explain
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="assistant",
                    kind="explain",
                    content=payload.explain,
                    step=1,
                    tokens_used=0,
                    model=model_name,
                ))
                # question
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="assistant",
                    kind="question",
                    content=payload.question,
                    step=1,
                    tokens_used=tokens_used,
                    model=model_name,
                ))
                await db.commit()

                # 返回新状态
                state = await get_tutor_state(db, user_id, chapter_id)
                yield _sse({"event": "result", "state": state.model_dump(mode="json")})

            except Exception as exc:
                logger.warning("tutor start failed chapter=%s: %s", chapter_id, exc)
                await db.rollback()
                yield _sse({"event": "error", "message": ERROR_MESSAGE})
                return

        # ========== ACTION: hint ==========
        elif action.action == "hint":
            if not _has_pending_question(rows):
                yield _sse({"event": "error", "message": "当前没有待回答的问题"})
                return

            current_q = _current_question(rows)
            step = _current_step(rows)

            yield _sse({"event": "stage", "stage": "thinking"})

            await db.commit()

            provider = await AIProviderFactory.create_provider(
                db=db, scenario="review", user_id=user_id
            )
            language = language_instruction(await user_locale(db, user_id))
            clearer = getattr(provider, "clear_last_usage", None)
            if callable(clearer):
                clearer()

            try:
                context = {
                    **base_context,
                    "step": step,
                    "history": history,
                    "current_question": current_q,
                }
                hint_text = await generate_tutor_hint(provider, context, language)
                tokens_used = _provider_tokens(provider)
                model_name = _model_name(provider)

                await lock_user_mutation(db, user_id)
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="assistant",
                    kind="hint",
                    content=hint_text,
                    step=step,
                    tokens_used=tokens_used,
                    model=model_name,
                ))
                await db.commit()

                state = await get_tutor_state(db, user_id, chapter_id)
                yield _sse({"event": "result", "state": state.model_dump(mode="json")})

            except Exception as exc:
                logger.warning("tutor hint failed chapter=%s: %s", chapter_id, exc)
                await db.rollback()
                yield _sse({"event": "error", "message": ERROR_MESSAGE})
                return

        # ========== ACTION: explain ==========
        elif action.action == "explain":
            if not _has_pending_question(rows):
                yield _sse({"event": "error", "message": "当前没有待回答的问题"})
                return

            current_q = _current_question(rows)
            step = _current_step(rows)

            yield _sse({"event": "stage", "stage": "thinking"})

            await db.commit()

            # 深度讲解是一次长文讲解，走主对话模型路由；苏格拉底出题/评估仍走 review。
            provider = await AIProviderFactory.create_provider(
                db=db, scenario="chat_main", user_id=user_id
            )
            language = language_instruction(await user_locale(db, user_id))
            clearer = getattr(provider, "clear_last_usage", None)
            if callable(clearer):
                clearer()

            try:
                context = {
                    **base_context,
                    "step": step,
                    "history": history,
                    "current_question": current_q,
                }
                deep_text = await generate_tutor_deep_explain(provider, context, language)
                tokens_used = _provider_tokens(provider)
                model_name = _model_name(provider)

                await lock_user_mutation(db, user_id)
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="assistant",
                    kind="deep_explain",
                    content=deep_text,
                    step=step,
                    tokens_used=tokens_used,
                    model=model_name,
                ))
                await db.commit()

                state = await get_tutor_state(db, user_id, chapter_id)
                yield _sse({"event": "result", "state": state.model_dump(mode="json")})

            except Exception as exc:
                logger.warning("tutor explain failed chapter=%s: %s", chapter_id, exc)
                await db.rollback()
                yield _sse({"event": "error", "message": ERROR_MESSAGE})
                return

        # ========== ACTION: answer ==========
        elif action.action == "answer":
            if not _has_pending_question(rows):
                yield _sse({"event": "error", "message": "当前没有待回答的问题"})
                return

            answer_text = (action.answer or "").strip()
            if not answer_text:
                # 理论上不会走到这里，Pydantic 已拦截；兜底
                yield _sse({"event": "error", "message": "回答不能为空"})
                return

            current_q = _current_question(rows)
            step = _current_step(rows)

            yield _sse({"event": "stage", "stage": "thinking"})

            await db.commit()

            provider = await AIProviderFactory.create_provider(
                db=db, scenario="review", user_id=user_id
            )
            language = language_instruction(await user_locale(db, user_id))
            clearer = getattr(provider, "clear_last_usage", None)
            if callable(clearer):
                clearer()

            try:
                context = {
                    **base_context,
                    "step": step,
                    "history": history,
                    "current_question": current_q,
                    "user_answer": answer_text,
                }
                eval_payload = await evaluate_tutor_answer(
                    provider, context, language, step, TOTAL_STEPS,
                    pilot_retry=bool(base_context.get("pilot_retry")),
                )
                tokens_used = _provider_tokens(provider)
                model_name = _model_name(provider)

                next_q = (eval_payload.next_question or "").strip()
                if eval_payload.verdict == "pass":
                    if step < TOTAL_STEPS and not next_q:
                        raise ValueError("tutor eval missing next_question for next step")
                elif not next_q:
                    raise ValueError("tutor eval missing follow-up question")

                await lock_user_mutation(db, user_id)

                # 1) user answer
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="user",
                    kind="answer",
                    content=answer_text,
                    step=step,
                    tokens_used=0,
                    model="",
                ))
                # 2) assistant feedback
                db.add(LessonTutorTurn(
                    user_id=user_id,
                    material_id=material_id,
                    chapter_id=chapter_id,
                    role="assistant",
                    kind="feedback",
                    content=eval_payload.feedback,
                    verdict=eval_payload.verdict,
                    step=step,
                    tokens_used=tokens_used,
                    model=model_name,
                ))

                # 3) 根据 verdict 处理
                if eval_payload.verdict == "pass":
                    if step < TOTAL_STEPS:
                        # 落下一步 explain + question
                        next_step = step + 1
                        if eval_payload.next_explain and eval_payload.next_explain.strip():
                            db.add(LessonTutorTurn(
                                user_id=user_id,
                                material_id=material_id,
                                chapter_id=chapter_id,
                                role="assistant",
                                kind="explain",
                                content=eval_payload.next_explain,
                                step=next_step,
                                tokens_used=0,
                                model=model_name,
                            ))
                        if eval_payload.next_question and eval_payload.next_question.strip():
                            db.add(LessonTutorTurn(
                                user_id=user_id,
                                material_id=material_id,
                                chapter_id=chapter_id,
                                role="assistant",
                                kind="question",
                                content=eval_payload.next_question,
                                step=next_step,
                                tokens_used=0,
                                model=model_name,
                            ))
                    else:
                        # step == 3，completed，不落 question
                        pass
                else:
                    # partial/fail：留在当前 step，落追问，并生成复习卡
                    await _maybe_create_review_card(
                        db,
                        user_id=user_id,
                        chapter_id=chapter_id,
                        current_q=current_q,
                        feedback=eval_payload.feedback,
                        step=step,
                        key_points=key_points,
                    )
                    if eval_payload.next_explain and eval_payload.next_explain.strip():
                        db.add(LessonTutorTurn(
                            user_id=user_id,
                            material_id=material_id,
                            chapter_id=chapter_id,
                            role="assistant",
                            kind="explain",
                            content=eval_payload.next_explain,
                            step=step,
                            tokens_used=0,
                            model=model_name,
                        ))
                    if eval_payload.next_question and eval_payload.next_question.strip():
                        db.add(LessonTutorTurn(
                            user_id=user_id,
                            material_id=material_id,
                            chapter_id=chapter_id,
                            role="assistant",
                            kind="question",
                            content=eval_payload.next_question,
                            step=step,
                            tokens_used=0,
                            model=model_name,
                        ))

                await db.commit()
                state = await get_tutor_state(db, user_id, chapter_id)
                yield _sse({"event": "result", "state": state.model_dump(mode="json")})

            except Exception as exc:
                logger.warning("tutor answer failed chapter=%s: %s", chapter_id, exc)
                await db.rollback()
                yield _sse({"event": "error", "message": ERROR_MESSAGE})
                return

        else:
            yield _sse({"event": "error", "message": "未知操作"})

    finally:
        if provider is not None:
            await close_provider_safely(provider)


def _provider_tokens(provider) -> int:
    getter = getattr(provider, "get_last_usage", None)
    if not callable(getter):
        return 0
    try:
        usage = getter() or {}
    except Exception:
        return 0
    if not isinstance(usage, dict):
        return 0
    try:
        return max(0, int(usage.get("total_tokens") or 0))
    except (TypeError, ValueError):
        return 0


def _model_name(provider) -> str:
    for attr in ("model", "model_name", "name"):
        value = getattr(provider, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
    return "unknown"
