"""Default (internal) memory pass for a synced ChatGPT chat: Maieutor's own AI, bounded, after the sync committed.

This module owns its transactions (one commit per step); the services it calls only flush.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatConversation, ChatMessage
from app.mcp.notify import notify_memories_staged
from app.models.learning_event import EventType
from app.models.memory import UserMemory
from app.services.background_runner import chat_turn_enrichment_runner
from app.services.event_tracker import EventTracker
from app.services.external_chat_settings_service import get_memory_source
from app.services.memory_service import (
    STAGED_REVIEW_STATUS,
    run_conversation_reflection,
    upsert_user_memories_from_turn,
)

logger = logging.getLogger(__name__)

_generation = itertools.count(1)
# (user, conversation) -> newest queued pass; older queued passes find themselves superseded and stand down.
_latest: dict[tuple[int, int], int] = {}


async def _last_exchange(db: AsyncSession, user_id: int, conversation_id: int) -> tuple[str, str] | None:
    owned = await db.scalar(
        select(ChatConversation.id).where(ChatConversation.id == conversation_id, ChatConversation.user_id == user_id)
    )
    if owned is None:
        return None
    rows = (
        await db.execute(
            select(ChatMessage.role, ChatMessage.content)
            .where(ChatMessage.conversation_id == conversation_id)
            .order_by(ChatMessage.id.desc())
            .limit(2)
        )
    ).all()
    if len(rows) == 2 and rows[0].role == "assistant" and rows[1].role == "user":
        return rows[1].content, rows[0].content
    return None


async def _step(db: AsyncSession, name: str, work: Callable[[], Awaitable[object]]) -> str:
    """Commit one step on success; a failing step never blocks the next one."""
    try:
        await work()
        await db.commit()
        return "ok"
    except Exception as exc:
        await db.rollback()
        logger.warning("synced chat enrichment step failed step=%s err=%s", name, type(exc).__name__)
        return "failed"


async def _staged_memories(db: AsyncSession, user_id: int) -> tuple[int, int]:
    """How many memories wait for the user's confirmation, and the newest such row (a per-pass identity)."""
    count, newest = (await db.execute(
        select(func.count(), func.max(UserMemory.id)).where(
            UserMemory.user_id == user_id, UserMemory.review_status == STAGED_REVIEW_STATUS,
        )
    )).one()
    return int(count or 0), int(newest or 0)


async def _record_activity(db: AsyncSession, user_id: int, conversation_id: int) -> None:
    stored_turns = await db.scalar(
        select(func.count()).select_from(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id, ChatMessage.role == "user",
        )
    ) or 0
    await EventTracker(db, user_id).track(
        EventType.AI_QUESTION_ASKED,
        {"conversation_id": conversation_id, "turns": stored_turns, "chat_mode": "chatgpt_sync"},
        source="chatgpt_sync",
        session_id=str(conversation_id),
        dedupe_key=f"chatgpt_sync:{conversation_id}:{stored_turns}",
    )


async def run_internal_memory_pass(session_factory, *, user_id: int, conversation_id: int) -> dict[str, str]:
    """At most one memory extraction (the chat's last exchange) and one gated reflection; never raises.

    Without a configured AI provider both fall back to the heuristics native chat uses, so it can cost nothing.
    """
    async with session_factory() as db:
        if await get_memory_source(db, user_id) != "internal":
            return {"skipped": "memory_source_mcp"}
        exchange = await _last_exchange(db, user_id, conversation_id)
        if exchange is None:
            return {"skipped": "no_exchange"}
        user_message, assistant_reply = exchange
        staged_before, _ = await _staged_memories(db, user_id)
        outcome = {
            "memory": await _step(db, "memory", lambda: upsert_user_memories_from_turn(
                conversation_id, user_message, assistant_reply, db, user_id=user_id)),
            "reflection": await _step(db, "reflection", lambda: run_conversation_reflection(
                conversation_id, db, user_id=user_id)),
            "activity": await _step(db, "activity", lambda: _record_activity(db, user_id, conversation_id)),
        }
        staged_after, newest = await _staged_memories(db, user_id)
        if staged_after > staged_before:
            outcome["notification"] = await _step(db, "notification", lambda: notify_memories_staged(
                db, user_id, count=staged_after - staged_before,
                dedupe_key=f"memory_staged:chatgpt:{conversation_id}:{newest}"))
        return outcome


def schedule_internal_memory_pass(session_factory, *, user_id: int, conversation_id: int) -> asyncio.Task[None]:
    """Queue the pass once the sync is committed.

    The pass reads the chat when it runs, so a newer sync of the same chat supersedes a queued one: a burst of
    syncs costs one running pass plus one queued, not one per call.
    """
    key = (user_id, conversation_id)
    generation = next(_generation)
    _latest[key] = generation

    async def work() -> None:
        if _latest.get(key) != generation:
            return
        try:
            await run_internal_memory_pass(session_factory, user_id=user_id, conversation_id=conversation_id)
        finally:
            if _latest.get(key) == generation:
                del _latest[key]

    return chat_turn_enrichment_runner.submit(("conversation", user_id, conversation_id), work)
