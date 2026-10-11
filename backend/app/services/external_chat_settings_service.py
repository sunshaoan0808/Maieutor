"""Per-user choice of who distils long-term memory from synced ChatGPT chats."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external_chat import ExternalChatSettings
from app.utils.mutation_lock import lock_user_mutation

# internal: Maieutor's own configured AI runs bounded memory extraction on synced chats (like native chat).
# mcp: ChatGPT distils a checkpoint and Maieutor only validates and stages it, with no model calls.
MEMORY_SOURCES = ("internal", "mcp")
DEFAULT_MEMORY_SOURCE = "internal"


async def get_memory_source(db: AsyncSession, user_id: int) -> str:
    value = await db.scalar(
        select(ExternalChatSettings.memory_source).where(ExternalChatSettings.user_id == user_id)
    )
    return value if value in MEMORY_SOURCES else DEFAULT_MEMORY_SOURCE


async def set_memory_source(db: AsyncSession, user_id: int, memory_source: str) -> str:
    """Flush-only; the caller owns the transaction."""
    if memory_source not in MEMORY_SOURCES:
        raise ValueError(f"memory_source must be one of {', '.join(MEMORY_SOURCES)}")
    await lock_user_mutation(db, user_id)
    row = await db.get(ExternalChatSettings, user_id)
    if row is None:
        db.add(ExternalChatSettings(user_id=user_id, memory_source=memory_source))
    else:
        row.memory_source = memory_source
    await db.flush()
    return memory_source
