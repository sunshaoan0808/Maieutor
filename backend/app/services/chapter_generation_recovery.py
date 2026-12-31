"""Startup recovery for abandoned chapter generation attempts and draw pregen catch-up."""
from __future__ import annotations

import logging
from datetime import datetime as dt

from sqlalchemy import select

from app.config import settings
from app.services.ai_budget_service import CST

logger = logging.getLogger(__name__)

# Modes that are resumed by ``run_draw_pregen_once`` / its scheduler rather than
# the request-scoped chapter generation runner.
_PREGEN_MODE = "draw_pregen"


async def recover_abandoned_generations(session_factory=None) -> int:
    """Re-submit chapter generation attempts orphaned by a process restart.

    The API runs as a single uvicorn worker per container, so on startup no
    in-process generation task can still be alive: every ``generating`` row is
    orphaned. We reuse its persisted lease/background token so late results
    from a previous process (or a duplicate submission) are fenced off by the
    existing token checks.

    Returns the number of attempts re-submitted.
    """
    from app.models.chapter_quiz import ChapterQuizAttempt
    from app.services.chapter_challenge_service import _submit_challenge_generation
    from app.services.chapter_draw_service import _spawn_remaining_cards
    from app.services.chapter_quiz_service import _submit_quiz_generation

    if session_factory is None:
        from app.database import async_session_maker as session_factory

    recovered = 0
    async with session_factory() as db:
        rows = (
            await db.scalars(
                select(ChapterQuizAttempt)
                .where(ChapterQuizAttempt.status == "generating")
                .order_by(ChapterQuizAttempt.id)
            )
        ).all()
        for row in rows:
            source = dict(row.source_json or {})
            mode = source.get("mode")
            if mode == _PREGEN_MODE:
                # Resumed by the nightly scheduler/catch-up (it reuses the
                # existing row and continues from the stored cards).
                continue
            if mode == "draw":
                bg_token = source.get("background_token")
                if source.get("generation_pending") and bg_token:
                    _spawn_remaining_cards(row.id, row.user_id, bg_token)
                    recovered += 1
                continue
            if mode == "challenge":
                if row.lease_token:
                    _submit_challenge_generation(
                        row.id, row.user_id, row.lease_token, source
                    )
                    recovered += 1
                continue
            # Legacy quiz attempts predate the explicit ``mode`` field.
            if mode in (None, "quiz") and row.lease_token:
                _submit_quiz_generation(row.id, row.user_id, row.lease_token, source)
                recovered += 1
    if recovered:
        logger.info("已恢复 %d 个被遗弃的章节生成任务", recovered)
    return recovered


async def draw_pregen_catchup(now: dt | None = None, session_factory=None) -> dict:
    """Run today's nightly pre-generation if the start is already past the window.

    Delegates to ``run_draw_pregen_once``: decks already ready are skipped
    without a model call, while a deck left ``generating`` by a crashed worker
    is reused and completed. The periodic scheduler calls the same worker, so
    startup and steady-state stay idempotent.
    """
    current = now.astimezone(CST) if now and now.tzinfo else (now or dt.now(CST))
    if current.hour < int(settings.DRAW_PREGEN_HOUR):
        return {"skipped": True, "reason": "before_pregen_hour", "day": current.strftime("%Y%m%d")}
    if not settings.DRAW_PREGEN_ENABLED:
        return {"skipped": True, "reason": "disabled", "day": current.strftime("%Y%m%d")}
    if session_factory is None:
        from app.database import async_session_maker as session_factory
    from app.services.draw_pregen_worker import run_draw_pregen_once

    return await run_draw_pregen_once(
        session_factory, day=current.strftime("%Y%m%d"), now=current
    )
