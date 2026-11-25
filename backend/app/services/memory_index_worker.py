"""Lifecycle-managed, bounded background synchronization of memory projections."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.config import settings
from app.models.user import User
from app.services.context_policy import ContextRequest
from app.services.memory_source_service import source_documents

logger = logging.getLogger(__name__)


async def sync_user_memory_index(session_factory, user_id, *, index=None, max_upserts=None):
    """Reconcile all source IDs; spend at most max_upserts embedding calls.

    SQL sessions close before external embedding calls. Failed/incomplete scans
    never purge index entries. Repeated cycles skip unchanged source versions.
    """
    if index is None:
        from app.services.memory_embedding_service import get_memory_index
        index = get_memory_index()
    maximum = settings.MEMORY_INDEX_MAX_UPSERTS_PER_CYCLE if max_upserts is None else max(0, int(max_upserts))
    existing = await index.metadata(user_id)
    valid, upserts, scanned = set(), 0, 0
    request = ContextRequest.from_query("")
    for kind in ("memory", "history", "raw", "experience"):
        cursor = 0
        while True:
            async with session_factory() as db:
                owner = await db.scalar(select(User.id).where(User.id == user_id, User.is_active.is_(True)))
                if owner is None:
                    await db.rollback()
                    await index.purge_user(user_id)
                    return {"scanned": scanned, "upserts": upserts, "deleted": len(existing)}
                documents = await source_documents(db, user_id, request, limit=200,
                                                    after_id=cursor, index_kind=kind)
            for doc in documents:
                key = f"{user_id}:{doc.source}"
                valid.add(key)
                scanned += 1
                previous = existing.get(key, {})
                if previous.get("source_version") != doc.version and upserts < maximum:
                    collection = await index.upsert(user_id, doc)
                    upserts += 1
                    # Deletion/consent changes may happen during external I/O.
                    async with session_factory() as verify_db:
                        active_owner = await verify_db.scalar(select(User.id).where(
                            User.id == user_id, User.is_active.is_(True)))
                        current = await source_documents(verify_db, user_id, ContextRequest.from_query(""),
                            sources=[doc.source], limit=1) if active_owner is not None else []
                    if active_owner is None:
                        await index.purge_user(user_id)
                        return {"scanned": scanned, "upserts": upserts, "deleted": len(existing) + 1}
                    if not current or current[0].version != doc.version:
                        await index.delete_version(user_id, doc, collection)

            if len(documents) < 200:
                break
            cursor = documents[-1].source.split(":", 1)[1]
            if kind != "experience":
                cursor = int(cursor)
    obsolete = [key for key in existing if key not in valid and key.startswith(f"{user_id}:")]
    await index.delete_ids(obsolete)
    return {"scanned": scanned, "upserts": upserts, "deleted": len(obsolete)}


class MemoryIndexWorker:
    def __init__(self, session_factory):
        self.factory = session_factory
        self._task = None
        self._stop = asyncio.Event()
        self._after_user = 0

    def start(self):
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="memory-index")

    async def stop(self):
        self._stop.set()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def run_once(self):
        if not settings.MEMORY_SEMANTIC_ENABLED:
            return {"status": "disabled"}
        # A configured feature flag is not proof that an embedding provider is
        # available. Avoid a noisy, billable retry cycle when no key was set.
        from app.services.memory_embedding_service import get_memory_index
        if not get_memory_index().configuration().enabled:
            self._after_user = 0
            return {"status": "unconfigured", "upserts": 0}
        # In production, an API key must never make every user\'s learning
        # notes eligible for external embedding without their explicit opt-in.
        if str(settings.ENVIRONMENT).lower() in {"prod", "production"}:
            permitted = [int(value.strip()) for value in str(
                settings.MEMORY_SEMANTIC_ALLOWED_USER_IDS).split(",")
                if value.strip().isdigit()]
            if not permitted:
                self._after_user = 0
                return {"status": "consent_required", "upserts": 0}
        else:
            permitted = None
        async with self.factory() as db:
            query = select(User.id).where(User.id > self._after_user, User.is_active.is_(True))
            if permitted is not None:
                query = query.where(User.id.in_(permitted))
            users = (await db.scalars(query.order_by(User.id).limit(20))).all()
        if not users:
            self._after_user = 0
            return {"status": "idle"}
        remaining = settings.MEMORY_INDEX_MAX_UPSERTS_PER_CYCLE
        total = 0
        for user_id in users:
            if self._stop.is_set():
                break
            try:
                result = await sync_user_memory_index(self.factory, user_id, max_upserts=remaining)
                remaining -= result["upserts"]
                total += result["upserts"]
            except Exception as exc:
                logger.warning("memory index unavailable error_type=%s", type(exc).__name__)
                self._after_user = user_id
                # A failed call may still be billable. Stop rather than spending
                # another full per-user allowance after losing partial counts.
                return {"status": "degraded", "upserts": total, "error_type": type(exc).__name__}
            self._after_user = user_id
            if remaining <= 0:
                break
        return {"status": "ok", "upserts": total}

    async def _loop(self):
        while not self._stop.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("memory index cycle failed error_type=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(self._stop.wait(), settings.MEMORY_INDEX_POLL_SECONDS)
            except asyncio.TimeoutError:
                pass
