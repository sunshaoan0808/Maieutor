"""Durable-ish in-process queue for material text extraction.

The upload request only records ``content_status='pending'`` and enqueues the
material id. One dispatcher task (bounded by ``MATERIAL_EXTRACT_CONCURRENCY``)
runs the expensive parser off the event loop and advances the state machine:

    pending -> extracting -> extracted | failed

A process restart resets stale ``extracting`` rows to ``pending`` and re-queues
every pending row that still has a source file, so no material can stay stuck.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.models.material import Material
from app.utils.error_safety import safe_exception_summary
from app.utils.file_extract import extract_text_isolated as _DEFAULT_EXTRACT_TEXT
from app.utils.paths import from_repo_relative
from app.utils.utc import utc_now_db

logger = logging.getLogger(__name__)

# Kept as a module attribute so tests can patch the extractor here.
extract_text_isolated = _DEFAULT_EXTRACT_TEXT

PARSE_ERROR_MAX_CHARS = 500
PARSE_ACTIVE_STATUSES = ("pending", "extracting", "failed")


def _resolve_extractor():
    """Prefer a patched extractor on either this module or material_service.

    Existing upload tests patch ``app.services.material_service.extract_text_isolated``;
    queue tests naturally patch this module. Resolving at call time supports both
    without duplicating extraction code.
    """
    candidate = globals().get("extract_text_isolated")
    if candidate is not None and candidate is not _DEFAULT_EXTRACT_TEXT:
        return candidate
    try:
        from app.services import material_service as material_service_module

        candidate = getattr(material_service_module, "extract_text_isolated", None)
        if candidate is not None and candidate is not _DEFAULT_EXTRACT_TEXT:
            return candidate
    except Exception:
        pass
    return _DEFAULT_EXTRACT_TEXT


def _default_concurrency() -> int:
    try:
        value = int(getattr(settings, "MATERIAL_EXTRACT_CONCURRENCY", 1) or 1)
    except (TypeError, ValueError):
        value = 1
    return max(1, value)


async def mark_material_failed(
    db: AsyncSession,
    *,
    material_id: int,
    user_id: int,
    message: Optional[str],
) -> None:
    """Roll back any partial state, then persist a safe, bounded failure."""

    error_text = (message or "资料解析失败")[:PARSE_ERROR_MAX_CHARS]
    try:
        if db.in_transaction():
            await db.rollback()
        material = await db.scalar(
            select(Material)
            .where(Material.id == int(material_id), Material.user_id == int(user_id))
            .execution_options(populate_existing=True)
        )
        if material is None:
            return
        material.content_status = "failed"
        material.parse_error = error_text
        material.parse_started_at = None
        await db.flush()
        await db.commit()
    except Exception as exc:  # pragma: no cover - last-resort diagnostics
        await db.rollback()
        logger.warning(
            "资料解析失败状态写入失败 material=%s: %s",
            material_id,
            safe_exception_summary(exc),
        )


async def _apply_pdf_extras(db: AsyncSession, material: Material) -> None:
    """Preserve the old degraded-by-design PDF figure and health behaviour."""

    if (material.file_type or "").lower().lstrip(".") != "pdf":
        return
    file_path = material.__dict__.get("file_path")
    if not file_path:
        return

    from app.services.material_service import MaterialService, attach_pdf_figures

    try:
        await attach_pdf_figures(material, file_path)
    except Exception as exc:
        logger.warning("PDF 图片提取降级: %s", safe_exception_summary(exc))
    try:
        await MaterialService(db)._apply_pdf_health_report(material, file_path)
    except Exception as exc:
        logger.warning("PDF 文字层体检降级: %s", safe_exception_summary(exc))


class MaterialParseQueue:
    """Async-queue backed material parser with restart recovery."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        *,
        concurrency: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._concurrency = self._normalise_concurrency(concurrency)
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self._queued: set[tuple[int, int]] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._worker: asyncio.Task[Any] | None = None

    @staticmethod
    def _normalise_concurrency(concurrency: int | None) -> int:
        if concurrency is None:
            return _default_concurrency()
        try:
            return max(1, int(concurrency))
        except (TypeError, ValueError):
            return 1

    @property
    def concurrency(self) -> int:
        return self._concurrency

    def bind_session_factory(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        self._session_factory = session_factory

    def set_concurrency(self, concurrency: int | None) -> None:
        self._concurrency = self._normalise_concurrency(concurrency)

    @property
    def is_running(self) -> bool:
        worker = self._worker
        if worker is None or worker.done():
            return False
        try:
            return worker.get_loop() is asyncio.get_running_loop()
        except RuntimeError:
            return False

    def enqueue(self, user_id: int, material_id: int) -> bool:
        """Queue an id once; returns ``False`` when it is already in flight."""

        key = (int(user_id), int(material_id))
        if key in self._queued:
            return False
        self._queued.add(key)
        self._queue.put_nowait(key)
        return True

    async def start(self) -> None:
        if self._session_factory is None:
            logger.warning("资料解析队列缺少数据库会话工厂，跳过启动")
            return
        if self.is_running:
            return
        await self._recover()
        self._worker = asyncio.create_task(self._run(), name="material-parse-worker")
        logger.info("资料解析队列已启动 concurrency=%s", self._concurrency)

    async def stop(self) -> None:
        """Stop dispatching new work and wait for in-flight parses to finish."""

        worker = self._worker
        self._worker = None
        if worker is not None and not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        tasks = list(self._tasks)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        logger.info("资料解析队列已停止")

    async def _recover(self) -> None:
        """Crash recovery: extracting -> pending, then re-queue pending files."""

        async with self._session_factory() as db:
            reset_result = await db.execute(
                update(Material)
                .where(Material.content_status == "extracting")
                .values(content_status="pending", parse_started_at=None)
            )
            await db.commit()
            rows = (
                await db.execute(
                    select(Material.id, Material.user_id).where(
                        Material.content_status == "pending",
                        Material.file_path.is_not(None),
                    )
                )
            ).all()
        reset_count = int(getattr(reset_result, "rowcount", 0) or 0)
        if reset_count:
            logger.warning(
                "资料解析启动恢复：%d 个 extracting 重置为 pending", reset_count
            )
        for material_id, user_id in rows:
            self.enqueue(int(user_id), int(material_id))

    async def _run(self) -> None:
        semaphore = asyncio.Semaphore(self._concurrency)
        while True:
            key = await self._queue.get()
            await semaphore.acquire()
            task = asyncio.create_task(
                self._process_item(key, semaphore),
                name=f"material-parse-{key[1]}",
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            self._queue.task_done()

    async def _process_item(
        self, key: tuple[int, int], semaphore: asyncio.Semaphore
    ) -> None:
        user_id, material_id = key
        try:
            async with self._session_factory() as db:
                material = await db.scalar(
                    select(Material).where(
                        Material.id == material_id,
                        Material.user_id == user_id,
                    )
                )
                if material is None or material.content_status != "pending":
                    return
                extracted = await self.process_inline(
                    db, material, user_id=user_id
                )
            if extracted:
                await self._finalize(user_id, material_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "资料解析任务异常 material=%s: %s",
                material_id,
                safe_exception_summary(exc),
            )
            try:
                async with self._session_factory() as db:
                    await mark_material_failed(
                        db,
                        material_id=material_id,
                        user_id=user_id,
                        message=safe_exception_summary(
                            exc, max_chars=PARSE_ERROR_MAX_CHARS
                        ),
                    )
            except Exception as mark_exc:  # pragma: no cover
                logger.warning(
                    "资料解析异常状态写入失败 material=%s: %s",
                    material_id,
                    safe_exception_summary(mark_exc),
                )
        finally:
            self._queued.discard(key)
            semaphore.release()

    async def process_inline(
        self,
        db: AsyncSession,
        material: Material,
        *,
        user_id: int,
    ) -> bool:
        """Claim and parse one material on the caller's session.

        Used by the worker (with a fresh session) and as a synchronous
        compatibility path when no worker is running (unit-level direct calls).
        Returns ``True`` only when text was extracted.
        """

        material_id = int(material.id)
        if int(material.user_id) != int(user_id):
            return False
        if material.content_status != "pending":
            return False

        material.content_status = "extracting"
        material.parse_started_at = utc_now_db()
        material.parse_attempts = int(material.parse_attempts or 0) + 1
        await db.flush()
        await db.commit()

        material = await db.scalar(
            select(Material)
            .where(Material.id == material_id, Material.user_id == int(user_id))
            .execution_options(populate_existing=True)
        )
        if material is None:
            return False
        file_path = material.__dict__.get("file_path")
        if not file_path:
            await mark_material_failed(
                db,
                material_id=material_id,
                user_id=int(user_id),
                message="资料缺少原始文件路径，无法解析",
            )
            return False

        extractor = _resolve_extractor()
        try:
            extracted = await asyncio.to_thread(
                extractor,
                from_repo_relative(str(file_path)),
                settings.MATERIAL_EXTRACT_MAX_CHARS,
                settings.MATERIAL_EXTRACT_TIMEOUT_SECONDS,
            )
        except TimeoutError as exc:
            logger.warning("资料文本提取超时 material=%s", material_id)
            await mark_material_failed(
                db,
                material_id=material_id,
                user_id=int(user_id),
                message=safe_exception_summary(exc, max_chars=PARSE_ERROR_MAX_CHARS)
                or "资料文本提取超时",
            )
            return False
        except Exception as exc:
            logger.warning(
                "资料文本提取失败 material=%s: %s",
                material_id,
                safe_exception_summary(exc),
            )
            await mark_material_failed(
                db,
                material_id=material_id,
                user_id=int(user_id),
                message=safe_exception_summary(exc, max_chars=PARSE_ERROR_MAX_CHARS),
            )
            return False

        if not extracted:
            await mark_material_failed(
                db,
                material_id=material_id,
                user_id=int(user_id),
                message="未能从资料中提取到文本内容",
            )
            return False

        try:
            material.content = extracted
            material.content_hash = hashlib.sha256(
                extracted.strip().encode("utf-8")
            ).hexdigest() if extracted.strip() else None
            material.content_status = "extracted"
            material.parse_error = None
            material.parse_started_at = None
            await _apply_pdf_extras(db, material)
            await db.flush()
            await db.commit()
            logger.info("资料解析完成 material=%s", material_id)
            return True
        except Exception as exc:
            logger.warning(
                "资料解析结果写入失败 material=%s: %s",
                material_id,
                safe_exception_summary(exc),
            )
            await mark_material_failed(
                db,
                material_id=material_id,
                user_id=int(user_id),
                message=safe_exception_summary(exc, max_chars=PARSE_ERROR_MAX_CHARS),
            )
            return False

    async def _finalize(self, user_id: int, material_id: int) -> None:
        """Rebuild retrieval projections/concepts after text becomes available."""

        if self._session_factory is None:
            return
        from app.services.concept_graph_service import sync_material_concepts
        from app.services.material_service import MaterialService

        async with self._session_factory() as db:
            material = await db.scalar(
                select(Material)
                .where(
                    Material.id == int(material_id),
                    Material.user_id == int(user_id),
                )
                .execution_options(populate_existing=True)
            )
            if material is None:
                return
            try:
                await MaterialService(db)._ingest_new_material(
                    material, user_id=int(user_id), sync_vectors=True
                )
                await db.commit()
            except Exception as exc:
                await db.rollback()
                logger.warning(
                    "资料解析完成后的检索投影降级 material=%s: %s",
                    material_id,
                    safe_exception_summary(exc),
                )

            material = await db.scalar(
                select(Material)
                .where(
                    Material.id == int(material_id),
                    Material.user_id == int(user_id),
                )
                .execution_options(populate_existing=True)
            )
            if material is None:
                return
            try:
                await sync_material_concepts(db, int(user_id), material)
                await db.commit()
            except Exception as exc:
                await db.rollback()
                logger.warning(
                    "资料解析完成后的概念抽取降级 material=%s: %s",
                    material_id,
                    safe_exception_summary(exc),
                )

            try:
                from app.services.material_auto_translation_service import (
                    maybe_enqueue_auto_translation,
                )

                if await maybe_enqueue_auto_translation(
                    db, int(user_id), int(material_id)
                ):
                    await db.commit()
            except Exception as exc:
                await db.rollback()
                logger.warning(
                    "资料解析完成后的自动翻译排队降级 material=%s: %s",
                    material_id,
                    safe_exception_summary(exc),
                )


_parse_queue: MaterialParseQueue | None = None


def configure_parse_queue(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    concurrency: int | None = None,
) -> MaterialParseQueue:
    global _parse_queue
    if _parse_queue is None:
        _parse_queue = MaterialParseQueue(session_factory, concurrency=concurrency)
    else:
        _parse_queue.bind_session_factory(session_factory)
        if concurrency is not None:
            _parse_queue.set_concurrency(concurrency)
    return _parse_queue


def get_parse_queue() -> MaterialParseQueue:
    global _parse_queue
    if _parse_queue is None:
        _parse_queue = MaterialParseQueue()
    return _parse_queue


def reset_parse_queue() -> None:
    """Testing hook: drop the process-local singleton."""
    global _parse_queue
    _parse_queue = None
