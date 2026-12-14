"""Core turn persistence, SQLite lock retries, and post-turn enrichment."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.factory import AIProviderFactory
from app.ai.base import close_provider_safely
from app.i18n import language_instruction, t, user_locale
from app.services.background_runner import chat_turn_enrichment_runner
from app.services.chat_progress import save_chat_progress
from app.utils.ai_errors import classify_ai_failure
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context

logger = logging.getLogger("app.routers.chat")

SQLITE_LOCK_RETRY_DELAYS = (0.25, 0.75, 1.5, 3.0)

# Correction markers that suggest the user made a mistake
CORRECTION_MARKERS = [
    # 中文纠正标识
    "不正确", "不对", "错了", "纠正", "更正", "准确地说", "应该是",
    "正确的是", "其实", "不太准确", "需要注意", "请注意",
    "让我纠正", "让我重新解释", "这里有个误解",
    "常见误解", "常见错误", "不完全正确",
    "有一点偏差", "不够准确", "并非如此",
    "事实上", "实际上", "严格来说",
    # 英文纠正标识
    "not correct", "actually", "incorrect", "wrong",
    "misconception", "let me correct", "let me clarify",
    "that's not quite", "not exactly", "not quite right",
    "common mistake", "be careful", "important to note",
]


async def detect_and_create_wrong_questions(
    user_msg: str,
    ai_reply: str,
    conversation_id: int,
    db: AsyncSession,
    user_id: int,
    *,
    turn_id: str,
    create_provider_fn: Optional[Callable[..., Awaitable[Any]]] = None,
) -> None:
    """After a completed reply, propose evidence-backed mistakes for confirmation."""
    # Asking a question does not demonstrate a misconception. Only the user's
    # own declarative answers can become candidate wrong questions.
    cleaned_user = " ".join((user_msg or "").split())
    if not cleaned_user or cleaned_user.endswith(("?", "？")):
        return
    if not any(marker in (ai_reply or "").lower() for marker in CORRECTION_MARKERS):
        return

    from app.services.behavior_evidence_service import resolve_analysis_time_zone
    from app.services.coach_time_service import current_time_line

    zone, origin = await resolve_analysis_time_zone(db, user_id)
    time_line = current_time_line(zone, unknown_time_zone=(origin != "coach_preference"))
    prompt = (
        "你是错题检测器。只判断用户自己陈述的观点或给出的答案是否有知识性错误。"
        "用户只是在提问不算错误；AI 自己的更正、补充和 AI 前面的错误也不算。"
        "每条结果必须提供 evidence，逐字摘自本次【用户消息】里出错的说法。"
        "只输出最多2条的 JSON 数组：\n"
        '[{"content":"错误的问题/概念","answer":"正确答案","explanation":"错误原因","evidence":"用户原话"}]\n'
        "找不到用户自己的明确错误就输出 []；不要解释。\n"
        + time_line
        + "\n"
        + wrap_untrusted_context(
            "待检测对话",
            f"用户消息：{user_msg[:500]}\nAI回复：{ai_reply[:800]}",
            source="chat_turn",
        )
    )
    provider = None
    try:
        from app.services.coach_drafts import create_action_draft
        from app.services.notification_service import record_notification

        provider_factory = create_provider_fn or AIProviderFactory.create_provider
        provider = await provider_factory(
            db=db, scenario="wrong_detect", user_id=user_id
        )
        locale = await user_locale(db, user_id)
        # Resolve all DB-backed configuration before releasing the read
        # snapshot. Draft creation below commits through a separate session.
        system_prompt = (
            "你是错题检测器。" + time_line + "\n只输出 JSON 数组。\n"
            + language_instruction(locale)
        )
        await db.rollback()
        raw = await provider.chat(
            messages=[{"role": "user", "content": prompt}],
            system_prompt=system_prompt,
            temperature=0.1,
        )
        reply = (raw or "").strip()
        if reply.startswith("###"):
            return
        if reply.startswith("```"):
            reply = re.sub(r"^```(?:json)?", "", reply, flags=re.IGNORECASE).strip()
            if reply.endswith("```"):
                reply = reply[:-3].strip()
        items = json.loads(reply)
        if not isinstance(items, list):
            return
        accepted = 0
        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            evidence = " ".join(str(item.get("evidence") or "").split())
            if len(evidence) < 4 or evidence not in cleaned_user:
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            draft = await create_action_draft(
                user_id,
                conversation_id,
                turn_id,
                f"auto_wrong:{accepted}",
                "add_wrong_question",
                {
                    "content": content,
                    "answer": str(item.get("answer") or ""),
                    "explanation": str(item.get("explanation") or ""),
                },
            )
            if draft.get("status") == "pending":
                accepted += 1
        if accepted:
            # No DB access since rollback: this starts a fresh short write
            # transaction, committed by the enrichment caller.
            await record_notification(
                db,
                user_id,
                kind="wrong_question",
                title=t("教练发现了可能的错题，等你确认", locale),
                body=t("确认后才会收入错题本；说得不对就点「忽略」。", locale),
                route=f"/conversations/{conversation_id}",
                action_label=t("去确认", locale),
                dedupe_key=f"auto_wrong:{conversation_id}:{turn_id}",
            )
            await db.flush()
    except Exception as exc:
        logger.warning("错题候选检测失败: %s", safe_exception_summary(exc))
    finally:
        await close_provider_safely(provider)


def is_sqlite_database_locked(exc: Exception) -> bool:
    if isinstance(exc, OperationalError) and "database is locked" in str(exc).lower():
        return True
    return (
        "sqlite3.operationalerror" in str(exc).lower()
        and "database is locked" in str(exc).lower()
    )


async def persist_streamed_chat_turn_once(
    *,
    body: Any,
    full_reply: str,
    user_id: int,
    sessionmaker,
    timeline: Optional[list[dict]] = None,
    consulted: Optional[dict] = None,
    save_progress_fn: Optional[Callable[..., Awaitable[Any]]] = None,
) -> None:
    saver = save_progress_fn or save_chat_progress
    kwargs: dict[str, Any] = {
        "body": body,
        "user_id": user_id,
        "content": full_reply,
        "status": "completed",
        "sessionmaker": sessionmaker,
        "timeline": timeline,
    }
    if consulted is not None:
        kwargs["consulted"] = consulted
    await saver(**kwargs)

    # 洞见沉淀：这一轮问的是哪份资料，只有这里还看得见（会话上不一定绑了 material_id）。
    material_id = getattr(body, "material_id", None)
    if material_id and getattr(body, "conversation_id", None):
        try:
            from app.services import insight_service

            await insight_service.capture_turn_insight(
                sessionmaker=sessionmaker,
                user_id=user_id,
                material_id=int(material_id),
                question=str(getattr(body, "message", "") or ""),
                answer=full_reply,
                conversation_id=int(body.conversation_id),
            )
        except Exception as exc:
            logger.warning("问答洞见落库失败: %s", safe_exception_summary(exc))


async def enrich_streamed_chat_turn(
    *,
    conversation_id: int,
    message: str,
    full_reply: str,
    chat_mode: str,
    turn_id: str,
    user_id: int,
    sessionmaker,
    detect_wrong_questions_fn: Optional[Callable[..., Awaitable[None]]] = None,
    create_provider_fn: Optional[Callable[..., Awaitable[Any]]] = None,
) -> None:
    """Best-effort summary, memory, reflection, mistake and event enrichment."""
    detect_fn = detect_wrong_questions_fn or (
        lambda u_msg, a_rep, conv_id, enrich_session, *, user_id, turn_id: detect_and_create_wrong_questions(
            u_msg,
            a_rep,
            conv_id,
            enrich_session,
            user_id=user_id,
            turn_id=turn_id,
            create_provider_fn=create_provider_fn,
        )
    )
    async with sessionmaker() as enrich_db:
        try:
            try:
                from app.services.coach_idle_digest_worker import run_digest_job

                await run_digest_job(sessionmaker, user_id, conversation_id)
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("对话摘要调度失败 code=%s", classify_ai_failure(e).code)

            try:
                from app.services.coach_chat_store import proactive_compact_conversation

                await proactive_compact_conversation(enrich_db, user_id, conversation_id)
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("后台上下文预整理失败: %s", safe_exception_summary(e))

            try:
                await detect_fn(
                    message,
                    full_reply,
                    conversation_id,
                    enrich_db,
                    user_id=user_id,
                    turn_id=turn_id,
                )
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("错题自动检测失败: %s", safe_exception_summary(e))

            try:
                from app.models.chat import ChatConversation
                from app.services import insight_service

                _conv = await enrich_db.scalar(
                    select(ChatConversation).where(ChatConversation.id == conversation_id)
                )
                _material_id = getattr(_conv, "material_id", None) if _conv else None
                if _material_id:
                    await insight_service.capture_turn_insight(
                        sessionmaker=sessionmaker,
                        user_id=user_id,
                        material_id=int(_material_id),
                        question=message,
                        answer=full_reply,
                        conversation_id=conversation_id,
                    )
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("问答洞见落库失败: %s", safe_exception_summary(e))

            try:
                from app.models.learning_event import EventType as _EVT
                from app.services.event_tracker import EventTracker as _ET

                _tracker = _ET(enrich_db, user_id=user_id)
                await _tracker.track(
                    event_type=_EVT.AI_QUESTION_ASKED,
                    event_data={
                        "conversation_id": conversation_id,
                        "message_len": len(message),
                        "reply_len": len(full_reply),
                        "chat_mode": chat_mode,
                    },
                    session_id=str(conversation_id),
                )
                await enrich_db.commit()
            except Exception as e:
                await enrich_db.rollback()
                logger.warning("学习事件追踪失败: %s", safe_exception_summary(e))
        except Exception as exc:
            await enrich_db.rollback()
            logger.warning(
                "流式对话后处理失败，但核心消息已保存: conversation_id=%s user_id=%s err=%s",
                conversation_id,
                user_id,
                safe_exception_summary(exc),
            )


async def persist_streamed_chat_turn(
    *,
    body: Any,
    full_reply: str,
    user_id: int,
    sessionmaker=None,
    timeline: Optional[list[dict]] = None,
    consulted: Optional[dict] = None,
    persist_once_fn: Optional[Callable[..., Awaitable[None]]] = None,
    sleep_fn: Optional[Callable[[float], Awaitable[Any]]] = None,
    enrich_fn: Optional[Callable[..., Awaitable[None]]] = None,
) -> Optional[asyncio.Task]:
    """Persist the recoverable part of a streamed chat turn before SSE success.

    Post-turn enrichment is detached from the stream and returned as a task:
    the client gets ``[DONE]`` without waiting for extra model calls, and a
    disconnect after the core save can no longer cancel memory extraction.
    """
    if not (body.conversation_id or body.study_session_id):
        return None

    if sessionmaker is None:
        from app.database import async_session_maker

        sessionmaker = async_session_maker

    persist_once = persist_once_fn or persist_streamed_chat_turn_once
    sleeper = sleep_fn or asyncio.sleep
    enricher = enrich_fn or enrich_streamed_chat_turn

    for attempt, delay in enumerate((0, *SQLITE_LOCK_RETRY_DELAYS), start=1):
        if delay:
            await sleeper(delay)
        try:
            persist_kwargs: dict[str, Any] = {
                "body": body,
                "full_reply": full_reply,
                "user_id": user_id,
                "sessionmaker": sessionmaker,
                "timeline": timeline,
            }
            if consulted is not None:
                persist_kwargs["consulted"] = consulted
            await persist_once(**persist_kwargs)
            break
        except Exception as exc:
            if is_sqlite_database_locked(exc) and attempt <= len(SQLITE_LOCK_RETRY_DELAYS):
                logger.warning(
                    "流式对话核心消息保存遇到 SQLite 写锁，准备重试: attempt=%s conversation_id=%s study_session_id=%s user_id=%s",
                    attempt,
                    body.conversation_id,
                    body.study_session_id,
                    user_id,
                )
                continue
            logger.warning(
                "流式对话核心消息保存失败: conversation_id=%s study_session_id=%s user_id=%s err=%s",
                body.conversation_id,
                body.study_session_id,
                user_id,
                safe_exception_summary(exc),
            )
            raise

    if not body.conversation_id:
        return None

    # Capture plain values only: the request body may hold base64 images.
    conversation_id = int(body.conversation_id)
    message = body.message
    chat_mode = body.chat_mode or "normal"
    return chat_turn_enrichment_runner.submit(
        ("conversation", int(user_id), conversation_id),
        lambda: enricher(
            conversation_id=conversation_id,
            message=message,
            full_reply=full_reply,
            chat_mode=chat_mode,
            turn_id=str(body.turn_id),
            user_id=int(user_id),
            sessionmaker=sessionmaker,
        ),
    )
