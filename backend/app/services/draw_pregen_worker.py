"""Nightly pre-generation of 15 knowledge cards for the active chapter.

The pool is stored as durable ``chapter_quiz_attempts`` rows, so it survives
restarts and is consumed by ``chapter_draw_service.start_draw`` without an
extra model call. Generation itself still passes through the app-wide AI
budget gate and usage ledger.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from sqlalchemy import select

from app.config import settings
from app.models.ai_settings import AIProviderSetting
from app.models.material import Chapter, Material
from app.models.session import StudySession
from app.services.ai_budget_service import CST
from app.services.chapter_draw_service import pregen_draw_cards

log = logging.getLogger(__name__)


async def latest_active_chapter_id(db, user_id: int) -> int | None:
    chapter_id = await db.scalar(
        select(StudySession.chapter_id)
        .where(
            StudySession.user_id == user_id,
            StudySession.chapter_id.is_not(None),
        )
        .order_by(StudySession.last_active_at.desc().nullslast(), StudySession.id.desc())
        .limit(1)
    )
    if chapter_id is not None:
        return int(chapter_id)
    chapter_id = await db.scalar(
        select(Chapter.id)
        .join(Material, Material.id == Chapter.material_id)
        .where(Material.user_id == user_id)
        .order_by(Chapter.id.desc())
        .limit(1)
    )
    return int(chapter_id) if chapter_id is not None else None


async def run_draw_pregen_once(session_factory, *, day: str | None = None, now: datetime | None = None) -> dict:
    """Generate one deck for every learner with an active AI provider."""
    current = now.astimezone(CST) if now and now.tzinfo else (now or datetime.now(CST))
    target_day = day or current.strftime("%Y%m%d")
    async with session_factory() as db:
        user_ids = (
            await db.scalars(
                select(AIProviderSetting.user_id)
                .where(
                    AIProviderSetting.enabled.is_(True),
                    AIProviderSetting.is_active.is_(True),
                )
                .distinct()
            )
        ).all()
    results = []
    for user_id in user_ids:
        try:
            async with session_factory() as db:
                chapter_id = await latest_active_chapter_id(db, int(user_id))
                if chapter_id is None:
                    results.append({"user_id": int(user_id), "status": "skipped", "reason": "no_chapter"})
                    continue
                result = await pregen_draw_cards(db, int(user_id), chapter_id, target_day)
                results.append({"user_id": int(user_id), "chapter_id": chapter_id, **result})
                log.info(
                    "draw pregen user=%s chapter=%s status=%s cards=%s",
                    user_id,
                    chapter_id,
                    result.get("status"),
                    result.get("generated"),
                )
        except Exception as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            if isinstance(detail, dict):
                detail = detail.get("code") or detail.get("message") or detail
            log.warning(
                "draw pregen failed user=%s: %s: %s",
                user_id,
                type(exc).__name__,
                detail,
            )
            results.append({"user_id": int(user_id), "status": "failed", "reason": type(exc).__name__})
    return {"day": target_day, "users": len(user_ids), "results": results}


async def run_scheduler(session_factory) -> None:
    """Daily worker: run after DRAW_PREGEN_HOUR (China Standard Time)."""
    last_day: str | None = None
    while True:
        try:
            now = datetime.now(CST)
            today = now.strftime("%Y%m%d")
            if now.hour >= int(settings.DRAW_PREGEN_HOUR) and last_day != today:
                await run_draw_pregen_once(session_factory, day=today, now=now)
                last_day = today
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("draw pregen scheduler tick failed: %s", exc)
        await asyncio.sleep(max(30, int(settings.DRAW_PREGEN_POLL_SECONDS)))
