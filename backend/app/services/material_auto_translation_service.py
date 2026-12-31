"""Automatic translation for small English study materials at import time.

The product rule is deliberately two-tiered:

* small English papers/articles are translated in the background immediately
  after import (or after a short lazy-PDF chapter hydration);
* large or complex books stay manual: the reader keeps the「翻译」button and
  the user decides whether to spend the tokens.

To keep automatic spend bounded, eligibility is capped by source characters,
PDF pages, top-level chapters and translation chunks.  Jobs are persisted as
``AgentJob`` rows so a deployment restart does not lose queued imports.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.factory import AIProviderFactory
from app.models.agent import AgentJob
from app.models.material import Chapter, Material
from app.services.material_translation_service import (
    TranslationSource,
    build_translation_note,
    latest_translation_note,
    load_translation_source,
    note_matches_source,
    run_translation,
)
from app.utils.error_safety import safe_exception_summary
from app.utils.utc import to_db_utc, utc_now_db

logger = logging.getLogger(__name__)

AUTO_TRANSLATE_AGENT = "material_translate"
AUTO_TRANSLATE_TASK = "auto_translate"
AUTO_TRANSLATE_SCENARIO = "material_auto_translate_v1"
AUTO_TRANSLATE_RUN_KEY_PREFIX = "material-auto-translate"

# A 34-page English paper (~52k source chars, 11 chunks) is intentionally
# inside the automatic tier.  The next English book on production is >160k
# chars and dozens of chunks, which stays manual.
AUTO_TRANSLATE_MAX_CHARS = 60_000
AUTO_TRANSLATE_MAX_PAGES = 60
AUTO_TRANSLATE_MAX_CHAPTERS = 8
AUTO_TRANSLATE_MAX_CHUNKS = 12

# File types whose body is expected to be text/PDF pages.  Images and other
# binary materials never enter automatic translation.
AUTO_TRANSLATE_FILE_TYPES = {
    "pdf",
    "md",
    "markdown",
    "txt",
    "text",
    "docx",
    "doc",
    "html",
    "htm",
    "epub",
}

_LATIN_RE = re.compile(r"[A-Za-z]")
_CJK_RE = re.compile(r"[\u3400-\u9fff]")


def is_english_dominant_text(text: str) -> bool:
    """Mirror the reader's English-dominant check (letters >> CJK)."""
    if not text:
        return False
    latin = len(_LATIN_RE.findall(text))
    cjk = len(_CJK_RE.findall(text))
    return latin >= 200 and latin > cjk * 4


def _file_type(material: Material) -> str:
    return str(material.file_type or "").lower().lstrip(".")


def _is_pdf(material: Material) -> bool:
    return _file_type(material) == "pdf"


def _page_count(material: Material) -> int:
    try:
        return int(material.page_count or 0)
    except (TypeError, ValueError):
        return 0


def auto_translation_material_reason(material: Material) -> str | None:
    """Return a stable skip reason for a material, or None if it is eligible."""
    if str(material.content_status or "") not in {"extracted", "partial"}:
        return "content_not_ready"
    if _file_type(material) not in AUTO_TRANSLATE_FILE_TYPES:
        return "unsupported_type"
    if _is_pdf(material) and material.pdf_text_layer is False:
        return "scanned_pdf"
    if _page_count(material) > AUTO_TRANSLATE_MAX_PAGES:
        return "too_many_pages"
    text = material.content if isinstance(material.content, str) else ""
    if len(text.strip()) > AUTO_TRANSLATE_MAX_CHARS:
        return "too_large"
    if not is_english_dominant_text(text):
        return "not_english"
    return None


def auto_translation_source_reason(text: str, chunk_count: int) -> str | None:
    """Final eligibility gate applied to the resolved translation source."""
    if not is_english_dominant_text(text):
        return "not_english"
    if len((text or "").strip()) > AUTO_TRANSLATE_MAX_CHARS:
        return "too_large"
    if int(chunk_count) > AUTO_TRANSLATE_MAX_CHUNKS:
        return "too_many_chunks"
    return None


def _run_key(user_id: int, material_id: int) -> str:
    return f"{AUTO_TRANSLATE_RUN_KEY_PREFIX}:{int(user_id)}:{int(material_id)}"


async def _top_chapters(db: AsyncSession, material_id: int) -> list[Chapter]:
    result = await db.execute(
        select(Chapter)
        .where(
            Chapter.material_id == material_id,
            Chapter.parent_id.is_(None),
        )
        .order_by(Chapter.order_index.nulls_last(), Chapter.id)
    )
    return list(result.scalars().all())


def _chapter_is_ready(chapter: Chapter) -> bool:
    return (
        str(chapter.content_status or "") == "ready"
        and bool((chapter.content or "").strip())
    )


def _pending_top_chapters(chapters: list[Chapter]) -> list[Chapter]:
    return [chapter for chapter in chapters if not _chapter_is_ready(chapter)]


async def maybe_enqueue_auto_translation(
    db: AsyncSession,
    user_id: int,
    material_id: int,
    *,
    now: datetime | None = None,
) -> bool:
    """Queue automatic translation once for an eligible material.

    Returns True only when a new AgentJob row was inserted.  Callers commit
    the surrounding transaction.  Partial lazy PDFs with ready cached notes
    are still queued when chapters are missing, because the cached note only
    covered the hydrated part of the paper.
    """
    material = await db.scalar(
        select(Material)
        .where(Material.id == int(material_id), Material.user_id == int(user_id))
        .execution_options(populate_existing=True)
    )
    if material is None:
        return False
    if auto_translation_material_reason(material) is not None:
        return False

    existing_job = await db.scalar(
        select(AgentJob).where(
            AgentJob.user_id == int(user_id),
            AgentJob.run_key == _run_key(user_id, material_id),
        )
    )
    if existing_job is not None:
        return False

    pending_chapters: list[Chapter] = []
    if _is_pdf(material):
        top = await _top_chapters(db, int(material_id))
        if len(top) > AUTO_TRANSLATE_MAX_CHAPTERS:
            return False
        pending_chapters = _pending_top_chapters(top)

    if not pending_chapters:
        source = await load_translation_source(db, material)
        if auto_translation_source_reason(source.text, len(source.chunks)) is not None:
            return False
        note = await latest_translation_note(
            db, user_id=int(user_id), material_id=int(material_id)
        )
        if note is not None and note_matches_source(note, source.fingerprint):
            return False

    observed = to_db_utc(now) if now is not None else utc_now_db()
    db.add(
        AgentJob(
            id=uuid4().hex,
            user_id=int(user_id),
            agent=AUTO_TRANSLATE_AGENT,
            task=AUTO_TRANSLATE_TASK,
            status="pending",
            scenario=AUTO_TRANSLATE_SCENARIO,
            run_key=_run_key(user_id, material_id),
            scheduled_for=observed,
            payload={"material_id": int(material_id)},
        )
    )
    await db.flush()
    logger.info("小体量英文资料已排队自动翻译 material=%s user=%s", material_id, user_id)
    return True


async def _hydrate_pending_pdf_chapters(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: int,
    material_id: int,
) -> str | None:
    """Extract missing lazy-PDF chapters without invoking a model.

    Returns a skip reason when hydration cannot safely complete, else None.
    """
    async with session_factory() as db:
        material = await db.scalar(
            select(Material)
            .where(Material.id == material_id, Material.user_id == user_id)
            .execution_options(populate_existing=True)
        )
        if material is None or not _is_pdf(material):
            return None
        top = await _top_chapters(db, material_id)
        pending = _pending_top_chapters(top)
        if not pending:
            return None
        if len(top) > AUTO_TRANSLATE_MAX_CHAPTERS:
            return "too_many_chapters"
        target_ids = [
            int(chapter.id)
            for chapter in pending
            if chapter.page_start is not None
        ]
        if len(target_ids) != len(pending):
            return "chapters_pending_without_pages"

    from app.services.material_service import get_material_service

    for chapter_id in target_ids:
        try:
            async with session_factory() as db:
                await get_material_service(db).ensure_chapter_content(
                    material_id, chapter_id, user_id=user_id
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - chapter prep is best-effort
            logger.warning(
                "自动翻译前章节提取失败 material=%s chapter=%s: %s",
                material_id,
                chapter_id,
                safe_exception_summary(exc),
            )
    return None


async def _load_candidate(
    db: AsyncSession, *, user_id: int, material_id: int
) -> Material | None:
    return await db.scalar(
        select(Material)
        .where(Material.id == material_id, Material.user_id == user_id)
        .execution_options(populate_existing=True)
    )


async def _translate_and_cache(
    db: AsyncSession,
    *,
    user_id: int,
    material: Material,
    source: TranslationSource,
) -> dict[str, Any]:
    provider = await AIProviderFactory.create_provider(db=db, user_id=user_id)
    result = await run_translation(ai=provider, chunks=source.chunks)
    existing = await latest_translation_note(
        db, user_id=user_id, material_id=int(material.id)
    )
    note = build_translation_note(
        user_id=user_id,
        material=material,
        content=result.content,
        source_hash=source.fingerprint,
        result=result,
    )
    if existing is None:
        db.add(note)
    else:
        existing.title = note.title
        existing.content = note.content
        existing.folder_path = note.folder_path
        existing.tags = note.tags
        note = existing
    await db.commit()
    await db.refresh(note)
    return {
        "status": "translated",
        "note_id": int(note.id),
        "source_chars": len(source.text),
        "segments": len(source.segments),
        "chunks": result.chunks,
        "calls": result.calls,
        "failed_chunks": len(result.failed_chunks),
    }


class MaterialAutoTranslationWorker:
    """Process queued small-English-material translation jobs one at a time."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        poll_interval_seconds: float = 10.0,
    ) -> None:
        self._session_factory = session_factory
        self._poll_interval_seconds = max(1.0, float(poll_interval_seconds))
        self._worker_id = f"material-auto-translation:{uuid4().hex[:12]}"
        self._running = False
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

    def snapshot(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "healthy": bool(self._task is not None and not self._task.done())
            if self._running
            else False,
            "worker_id": self._worker_id,
        }

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(
            self._run(), name="material-auto-translation-worker"
        )

    async def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        while self._running:
            try:
                processed = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep the queue alive
                logger.warning(
                    "自动翻译队列轮询异常: %s", safe_exception_summary(exc)
                )
                processed = False
            timeout = 0.2 if processed else self._poll_interval_seconds
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=timeout)
            except asyncio.TimeoutError:
                continue

    async def _claim_next(
        self, *, now: datetime | None = None
    ) -> tuple[str, int, int] | None:
        observed = to_db_utc(now) if now is not None else utc_now_db()
        async with self._session_factory() as db:
            job = await db.scalar(
                select(AgentJob)
                .where(
                    AgentJob.agent == AUTO_TRANSLATE_AGENT,
                    AgentJob.task == AUTO_TRANSLATE_TASK,
                    AgentJob.status == "pending",
                    or_(
                        AgentJob.scheduled_for.is_(None),
                        AgentJob.scheduled_for <= observed,
                    ),
                )
                .order_by(
                    AgentJob.scheduled_for.asc().nullsfirst(),
                    AgentJob.created_at.asc(),
                    AgentJob.id.asc(),
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            payload = job.payload if isinstance(job.payload, dict) else {}
            material_id = int(payload.get("material_id") or 0)
            job.status = "running"
            job.attempt_count = int(job.attempt_count or 0) + 1
            job.started_at = observed
            job.lease_owner = self._worker_id
            job.lease_expires_at = observed + timedelta(minutes=15)
            await db.commit()
            return str(job.id), int(job.user_id), material_id

    async def _finish_job(
        self,
        job_id: str,
        *,
        status: str,
        result: dict[str, Any],
        summary: str,
    ) -> None:
        async with self._session_factory() as db:
            job = await db.scalar(
                select(AgentJob).where(AgentJob.id == job_id)
            )
            if job is None:
                return
            job.status = status
            job.result = result
            job.summary = summary[:500]
            job.finished_at = utc_now_db()
            job.lease_owner = None
            job.lease_expires_at = None
            await db.commit()

    async def _process(
        self, *, user_id: int, material_id: int
    ) -> dict[str, Any]:
        if material_id <= 0:
            return {"status": "skipped", "reason": "missing_material_id"}

        async with self._session_factory() as db:
            material = await _load_candidate(
                db, user_id=user_id, material_id=material_id
            )
            if material is None:
                return {"status": "skipped", "reason": "material_missing"}
            reason = auto_translation_material_reason(material)
            if reason is not None:
                return {"status": "skipped", "reason": reason}

        hydration_reason = await _hydrate_pending_pdf_chapters(
            self._session_factory,
            user_id=user_id,
            material_id=material_id,
        )
        if hydration_reason is not None:
            return {"status": "skipped", "reason": hydration_reason}
        if _is_pdf(material):
            async with self._session_factory() as db:
                top = await _top_chapters(db, material_id)
                pending = _pending_top_chapters(top)
                if pending:
                    return {"status": "skipped", "reason": "chapters_pending"}

        async with self._session_factory() as db:
            material = await _load_candidate(
                db, user_id=user_id, material_id=material_id
            )
            if material is None:
                return {"status": "skipped", "reason": "material_missing"}
            source = await load_translation_source(db, material)
            reason = auto_translation_source_reason(
                source.text, len(source.chunks)
            )
            if reason is not None:
                return {"status": "skipped", "reason": reason}
            note = await latest_translation_note(
                db, user_id=user_id, material_id=material_id
            )
            if note is not None and note_matches_source(note, source.fingerprint):
                return {
                    "status": "cached",
                    "note_id": int(note.id),
                    "source_chars": len(source.text),
                    "chunks": len(source.chunks),
                }
            logger.info(
                "自动翻译开始 material=%s chars=%s chunks=%s",
                material_id,
                len(source.text),
                len(source.chunks),
            )
            outcome = await _translate_and_cache(
                db,
                user_id=user_id,
                material=material,
                source=source,
            )
            logger.info(
                "自动翻译完成 material=%s chunks=%s note=%s",
                material_id,
                outcome.get("chunks"),
                outcome.get("note_id"),
            )
            return outcome

    async def run_once(self, *, now: datetime | None = None) -> bool:
        claimed = await self._claim_next(now=now)
        if claimed is None:
            return False
        job_id, user_id, material_id = claimed
        try:
            result = await self._process(
                user_id=user_id, material_id=material_id
            )
            status = "completed"
            summary = f"auto translation {result.get('status')}: {result.get('reason') or ''}".strip()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - persist failure for operators
            await self._finish_job(
                job_id,
                status="failed",
                result={"status": "failed", "error": safe_exception_summary(exc)},
                summary=safe_exception_summary(exc),
            )
            logger.warning(
                "自动翻译失败 material=%s: %s",
                material_id,
                safe_exception_summary(exc),
            )
            return True
        await self._finish_job(
            job_id, status=status, result=result, summary=summary
        )
        return True


async def backfill_small_english_materials(
    session_factory: async_sessionmaker[AsyncSession],
) -> int:
    """One-shot startup backfill for existing small English materials.

    This upgrades a previously cached partial translation (for example a lazy
    PDF whose later chapters were not hydrated yet) to a complete one, and
    catches small English imports created before this feature shipped.
    Already queued/completed materials are deduplicated by run_key.
    """
    queued = 0
    async with session_factory() as db:
        materials = list(
            (
                await db.execute(
                    select(Material).where(
                        Material.content_status.in_(("extracted", "partial")),
                        Material.content.is_not(None),
                        or_(
                            Material.page_count.is_(None),
                            Material.page_count <= AUTO_TRANSLATE_MAX_PAGES,
                        ),
                        func.length(Material.content) <= AUTO_TRANSLATE_MAX_CHARS,
                    )
                )
            )
            .scalars()
            .all()
        )
        for material in materials:
            if await maybe_enqueue_auto_translation(
                db, int(material.user_id), int(material.id)
            ):
                queued += 1
        await db.commit()
    if queued:
        logger.info("自动翻译启动回填：排队 %d 份小体量英文资料", queued)
    return queued
