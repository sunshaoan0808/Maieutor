"""Daily background pre-generation of interactive H5P courseware.

Each run scans users with an active AI provider, fills missing chapter H5P
packages in small batches, and stops at both a chapter-count cap and a daily
per-user token cap. The existing monthly AI budget gate is still enforced by
``AIProviderFactory``; these caps only keep background generation modest.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import exists, func, select

from app.config import settings
from app.models.ai_settings import AIProviderSetting
from app.models.h5p import H5PPackage, H5PPregenChapterFailure
from app.models.material import Chapter, Material
from app.services.ai_budget_service import CST
from app.services.chapter_challenge_ai import is_outline_only_content
from app.services.chapter_text import resolve_chapter_text

log = logging.getLogger(__name__)


def _db_now(now: datetime | None = None) -> datetime:
    """Return naive-UTC database time for the given (possibly CST-aware) now."""
    current = now or datetime.now(CST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=CST)
    return current.astimezone(timezone.utc).replace(tzinfo=None)


async def _active_user_ids(session_factory) -> list[int]:
    async with session_factory() as db:
        rows = (
            await db.scalars(
                select(AIProviderSetting.user_id)
                .where(
                    AIProviderSetting.enabled.is_(True),
                    AIProviderSetting.is_active.is_(True),
                    AIProviderSetting.model.is_not(None),
                    AIProviderSetting.model != "",
                )
                .distinct()
            )
        ).all()
    return [int(uid) for uid in rows]


async def _missing_chapters(
    db,
    user_id: int,
    limit: int,
    *,
    now: datetime | None = None,
    cooldown_hours: int | None = None,
) -> list[Chapter]:
    """Chapters owned by the user that do not have any H5P package yet.

    Chapters whose recent pregen attempts failed are cooled down and skipped
    so permanently failing chapters do not starve the rest of the queue.
    """
    hours = (
        int(settings.H5P_PREGEN_FAILURE_COOLDOWN_HOURS)
        if cooldown_hours is None
        else int(cooldown_hours)
    )
    filters = [
        Material.user_id == user_id,
        ~exists(select(H5PPackage.id).where(H5PPackage.chapter_id == Chapter.id)),
    ]
    if hours > 0:
        cutoff = _db_now(now) - timedelta(hours=hours)
        filters.append(
            ~exists(
                select(H5PPregenChapterFailure.chapter_id).where(
                    H5PPregenChapterFailure.chapter_id == Chapter.id,
                    H5PPregenChapterFailure.last_failed_at > cutoff,
                )
            )
        )
    stmt = (
        select(Chapter)
        .join(Material, Material.id == Chapter.material_id)
        .where(*filters)
        .order_by(Chapter.id.asc())
        .limit(max(1, limit))
    )
    return list((await db.scalars(stmt)).all())


async def _record_chapter_failure(
    db, user_id: int, chapter_id: int, error: str, *, when: datetime
) -> None:
    """Remember a failed pregen attempt for cooldown scheduling."""
    try:
        row = await db.get(H5PPregenChapterFailure, chapter_id)
        if row is None:
            row = H5PPregenChapterFailure(
                chapter_id=chapter_id,
                user_id=user_id,
                failure_count=1,
                last_failed_at=when,
                last_error=(error or "")[:500] or None,
            )
            db.add(row)
        else:
            row.user_id = user_id
            row.failure_count = int(row.failure_count or 0) + 1
            row.last_failed_at = when
            row.last_error = (error or "")[:500] or None
        await db.commit()
    except Exception as exc:  # pragma: no cover - best effort bookkeeping
        await db.rollback()
        log.warning("h5p pregen failure record failed chapter=%s: %s", chapter_id, exc)


async def _run_for_user(
    session_factory,
    user_id: int,
    *,
    max_chapters: int,
    max_tokens: int,
    generation_max_tokens: int,
    eval_max_tokens: int,
    now: datetime | None = None,
) -> dict:
    # Imported lazily to keep the worker usable in isolation and avoid import cycles.
    from app.routers.h5p import (
        _close_provider,
        _generate_h5p_content_with_quality,
        _get_provider,
        _save_generated_h5p_package,
    )

    generated = 0
    skipped = 0
    failed = 0
    tokens_used = 0
    chapters_seen = 0
    reason = "completed"

    async with session_factory() as db:
        chapters = await _missing_chapters(db, user_id, max(1, max_chapters) * 6, now=now)
        if not chapters and int(settings.H5P_PREGEN_FAILURE_COOLDOWN_HOURS) > 0:
            cutoff = _db_now(now) - timedelta(
                hours=int(settings.H5P_PREGEN_FAILURE_COOLDOWN_HOURS)
            )
            cooling = await db.scalar(
                select(func.count())
                .select_from(H5PPregenChapterFailure)
                .where(
                    H5PPregenChapterFailure.user_id == user_id,
                    H5PPregenChapterFailure.last_failed_at > cutoff,
                )
            )
            if int(cooling or 0) > 0:
                reason = "cooldown"
        provider = None
        language = ""
        try:
            for chapter in chapters:
                if generated >= max_chapters:
                    reason = "max_chapters"
                    break
                if tokens_used >= max_tokens:
                    reason = "max_tokens"
                    break
                chapters_seen += 1
                material = await db.get(Material, chapter.material_id)
                if material is None:
                    skipped += 1
                    continue
                body, _ = resolve_chapter_text(material.content, chapter, force_material=True)
                if not body.strip() or len(body) < 200 or is_outline_only_content(body):
                    skipped += 1
                    continue
                usage_sink: dict = {"tokens": 0}
                try:
                    if provider is None:
                        provider, language = await _get_provider(db, user_id)
                    content_json, _learner_eval, _retried, chapter_tokens = (
                        await _generate_h5p_content_with_quality(
                            provider,
                            language,
                            chapter.title,
                            body,
                            generation_max_tokens=generation_max_tokens,
                            eval_max_tokens=eval_max_tokens,
                            usage_sink=usage_sink,
                        )
                    )
                    await _save_generated_h5p_package(db, user_id, chapter, content_json)
                    generated += 1
                    tokens_used += int(chapter_tokens or 0)
                    log.info(
                        "h5p pregen user=%s chapter=%s tokens=%s total_tokens=%s",
                        user_id,
                        chapter.id,
                        chapter_tokens,
                        tokens_used,
                    )
                except HTTPException as exc:
                    tokens_used += int(usage_sink.get("tokens") or 0)
                    if exc.status_code == 402:
                        reason = "ai_budget_exhausted"
                        break
                    failed += 1
                    await _record_chapter_failure(
                        db, user_id, chapter.id, str(exc.detail), when=_db_now(now)
                    )
                    log.warning(
                        "h5p pregen chapter failed user=%s chapter=%s status=%s detail=%s total_tokens=%s",
                        user_id,
                        chapter.id,
                        exc.status_code,
                        str(exc.detail)[:200],
                        tokens_used,
                    )
                except Exception as exc:
                    tokens_used += int(usage_sink.get("tokens") or 0)
                    failed += 1
                    await _record_chapter_failure(
                        db,
                        user_id,
                        chapter.id,
                        f"{type(exc).__name__}: {exc}",
                        when=_db_now(now),
                    )
                    log.warning(
                        "h5p pregen chapter failed user=%s chapter=%s: %s: %s total_tokens=%s",
                        user_id,
                        chapter.id,
                        type(exc).__name__,
                        str(exc)[:200],
                        tokens_used,
                    )
        finally:
            if provider is not None:
                await _close_provider(provider)

    return {
        "user_id": user_id,
        "generated": generated,
        "tokens_used": tokens_used,
        "chapters_seen": chapters_seen,
        "skipped": skipped,
        "failed": failed,
        "reason": reason,
    }


async def run_h5p_pregen_once(
    session_factory,
    *,
    day: str | None = None,
    now: datetime | None = None,
) -> dict:
    current = now.astimezone(CST) if now and now.tzinfo else (now or datetime.now(CST))
    target_day = day or current.strftime("%Y%m%d")
    user_ids = await _active_user_ids(session_factory)
    results = []
    for uid in user_ids:
        try:
            result = await _run_for_user(
                session_factory,
                uid,
                max_chapters=int(settings.H5P_PREGEN_MAX_CHAPTERS),
                max_tokens=int(settings.H5P_PREGEN_DAILY_MAX_TOKENS),
                generation_max_tokens=int(settings.H5P_GENERATION_MAX_TOKENS),
                eval_max_tokens=int(settings.H5P_EVAL_MAX_TOKENS),
                now=current,
            )
        except Exception as exc:
            log.warning(
                "h5p pregen failed user=%s: %s: %s",
                uid,
                type(exc).__name__,
                str(exc)[:200],
            )
            result = {"user_id": uid, "generated": 0, "failed": 1, "reason": type(exc).__name__}
        results.append(result)
    return {"day": target_day, "users": len(user_ids), "results": results}


async def run_scheduler(session_factory) -> None:
    """Daily worker: run after H5P_PREGEN_HOUR (China Standard Time)."""
    start = datetime.now(CST)
    # Starting the service after today's run window should not trigger an immediate
    # batch; the next run is today only when the configured hour is still ahead.
    last_day: str | None = (
        start.strftime("%Y%m%d") if start.hour >= int(settings.H5P_PREGEN_HOUR) else None
    )
    while True:
        try:
            now = datetime.now(CST)
            today = now.strftime("%Y%m%d")
            if now.hour >= int(settings.H5P_PREGEN_HOUR) and last_day != today:
                summary = await run_h5p_pregen_once(session_factory, day=today, now=now)
                last_day = today
                log.info("h5p pregen finished day=%s summary=%s", today, summary)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("h5p pregen scheduler tick failed: %s", exc)
        await asyncio.sleep(max(30, int(settings.H5P_PREGEN_POLL_SECONDS)))
