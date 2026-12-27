"""Automatic translation for small English materials at import time."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.agent import AgentJob
from app.models.material import Material
from app.models.note import Note
from app.models.user import User
from app.services.material_auto_translation_service import (
    AUTO_TRANSLATE_MAX_CHARS,
    AUTO_TRANSLATE_MAX_CHUNKS,
    MaterialAutoTranslationWorker,
    auto_translation_material_reason,
    auto_translation_source_reason,
    backfill_small_english_materials,
    is_english_dominant_text,
    maybe_enqueue_auto_translation,
)


class FakeAI:
    async def chat(self, **kwargs):
        return "中文译文"


class AutoTranslationHelpersTests(unittest.TestCase):
    def test_english_dominant_matches_reader_rule(self):
        self.assertTrue(is_english_dominant_text("This paper studies solder joints. " * 20))
        self.assertFalse(is_english_dominant_text("中文主体 " * 100 + "English words"))
        self.assertFalse(is_english_dominant_text("short"))

    def test_source_thresholds_bound_automatic_token_spend(self):
        english = "This is an English paragraph. " * 100
        self.assertIsNone(auto_translation_source_reason(english, 2))
        self.assertEqual(
            auto_translation_source_reason(english, AUTO_TRANSLATE_MAX_CHUNKS + 1),
            "too_many_chunks",
        )
        self.assertEqual(
            auto_translation_source_reason("A" * (AUTO_TRANSLATE_MAX_CHARS + 1), 1),
            "too_large",
        )
        self.assertEqual(auto_translation_source_reason("中文" * 200, 1), "not_english")


class MaterialAutoTranslationWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "auto.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            user = User(username="auto-owner", email="auto@test.dev", hashed_password="x")
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)
            self.small = Material(
                user_id=self.user_id,
                title="Small English Paper",
                content="This paper studies gold thickness and solder joint embrittlement. " * 20,
                file_type="pdf",
                content_status="extracted",
                page_count=10,
                pdf_text_layer=True,
            )
            self.large = Material(
                user_id=self.user_id,
                title="Huge English Book",
                content="This is a huge English book. " * 3000,
                file_type="pdf",
                content_status="extracted",
                page_count=500,
            )
            self.chinese = Material(
                user_id=self.user_id,
                title="中文资料",
                content="这是一份中文学习资料，内容很长。" * 1000,
                file_type="pdf",
                content_status="extracted",
            )
            db.add_all([self.small, self.large, self.chinese])
            await db.flush()
            self.small_id = int(self.small.id)
            self.large_id = int(self.large.id)
            self.chinese_id = int(self.chinese.id)

    async def asyncTearDown(self) -> None:
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_enqueue_skips_large_and_chinese_materials(self):
        async with self.factory.begin() as db:
            self.assertEqual(
                auto_translation_material_reason(
                    await db.scalar(select(Material).where(Material.id == self.large_id))
                ),
                "too_many_pages",
            )
            self.assertEqual(
                auto_translation_material_reason(
                    await db.scalar(select(Material).where(Material.id == self.chinese_id))
                ),
                "not_english",
            )
            self.assertFalse(
                await maybe_enqueue_auto_translation(db, self.user_id, self.large_id)
            )
            self.assertFalse(
                await maybe_enqueue_auto_translation(db, self.user_id, self.chinese_id)
            )
            self.assertEqual(
                (await db.execute(select(AgentJob))).scalars().all(), []
            )

    async def test_worker_translates_and_caches_small_english_material(self):
        async with self.factory.begin() as db:
            self.assertTrue(
                await maybe_enqueue_auto_translation(db, self.user_id, self.small_id)
            )
            # Second enqueue for the same material is deduplicated by run_key.
            self.assertFalse(
                await maybe_enqueue_auto_translation(db, self.user_id, self.small_id)
            )

        worker = MaterialAutoTranslationWorker(self.factory)
        with patch(
            "app.services.material_auto_translation_service.AIProviderFactory.create_provider",
            new=AsyncMock(return_value=FakeAI()),
        ):
            self.assertTrue(await worker.run_once())
            self.assertFalse(await worker.run_once())

        async with self.factory() as db:
            note = await db.scalar(
                select(Note).where(
                    Note.user_id == self.user_id,
                    Note.material_id == self.small_id,
                    Note.note_type == "translation",
                )
            )
            self.assertIsNotNone(note)
            self.assertIn("中文译文", note.content or "")
            job = await db.scalar(select(AgentJob).where(AgentJob.run_key.like(f"%:{self.small_id}")))
            self.assertEqual(job.status, "completed")
            self.assertEqual(job.result.get("status"), "translated")

    async def test_backfill_queues_existing_small_english_only(self):
        queued = await backfill_small_english_materials(self.factory)
        self.assertEqual(queued, 1)
        async with self.factory() as db:
            jobs = (await db.execute(select(AgentJob))).scalars().all()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0].payload.get("material_id"), self.small_id)
        # A restart/backfill pass does not keep creating duplicate jobs.
        self.assertEqual(await backfill_small_english_materials(self.factory), 0)
