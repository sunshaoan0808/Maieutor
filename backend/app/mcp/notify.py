"""Bell entries for synced ChatGPT chats. Flush-only: callers own the transaction."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatConversation
from app.services.notification_service import record_notification


async def notify_chat_synced(db: AsyncSession, user_id: int, result: dict) -> None:
    """One entry per chat, refreshed by each sync that adds turns, so the bell shows the latest state."""
    if result.get("status") != "ok" or not result.get("appended_turns"):
        return
    conversation_id = int(result["conversation_id"])
    title = await db.scalar(select(ChatConversation.title).where(ChatConversation.id == conversation_id))
    stored = (result.get("conversation_sync") or {}).get("stored_turns") or 0
    await record_notification(
        db, user_id, kind="chatgpt_sync", title=f"ChatGPT 对话已同步：{(title or '未命名对话')[:60]}",
        body=f"本次新增 {result['appended_turns']} 轮，现在共 {stored} 轮。",
        route=f"/conversations/{conversation_id}", action_label="查看对话",
        dedupe_key=f"chatgpt_sync:{conversation_id}", refresh=True,
    )


async def notify_memories_staged(db: AsyncSession, user_id: int, *, count: int, dedupe_key: str) -> None:
    if count <= 0:
        return
    await record_notification(
        db, user_id, kind="memory", title=f"从 ChatGPT 对话里整理出 {count} 条待确认记忆",
        body="确认后才会用于以后的回答和复习建议，不想要的可以直接忽略。",
        route="/memory", action_label="去确认", dedupe_key=dedupe_key,
    )
