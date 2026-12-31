"""Nightly 15-card pre-generation pool and draw hand consumption."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.database import Base
from app.models.ai_settings import AIProviderSetting
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.material import Chapter, Material
from app.models.user import User
from app.services import chapter_draw_service as service
from app.services import draw_pregen_worker as worker


def _content() -> str:
    lines = [
        f"Core principle {i}: process step {i} keeps energy balanced and predictable."
        for i in range(15)
    ]
    return "\n".join(lines)


class DrawPregenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "pregen.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            owner = User(
                username="pregen-owner",
                email="pregen-owner@example.test",
                hashed_password="h",
            )
            db.add(owner)
            await db.flush()
            self.uid = owner.id
            material = Material(user_id=owner.id, title="Physics")
            db.add(material)
            await db.flush()
            chapter = Chapter(
                material_id=material.id,
                title="Principles",
                content=_content(),
            )
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id
            db.add(
                AIProviderSetting(
                    user_id=owner.id,
                    provider_name="deepseek",
                    display_name="DeepSeek",
                    enabled=True,
                    is_active=True,
                )
            )

        self.cursor = 0
        self.provider = SimpleNamespace(
            model="test-model", chat=AsyncMock(side_effect=self._chat)
        )
        self.stub = patch.object(
            service, "_provider", AsyncMock(return_value=(self.provider, "English"))
        )
        self.stub.start()

    async def asyncTearDown(self):
        self.stub.stop()
        await self.engine.dispose()
        self.temp.cleanup()

    def _cards(self, count: int) -> dict:
        cards = []
        for offset in range(count):
            i = self.cursor + offset
            cards.append(
                {
                    "index": offset,
                    "type": "card",
                    "prompt": f"What does core principle {i} describe?",
                    "answer": f"The process step {i} keeps energy balanced.",
                    "hint": f"Recall step {i}.",
                    "explanation": f"It is a must-memorize core principle {i}.",
                    "source_quote": f"Core principle {i}: process step {i} keeps energy balanced and predictable.",
                    "concept_id": None,
                }
            )
        self.cursor += count
        return {"cards": cards}

    async def _chat(self, messages, **kwargs):
        content = messages[0]["content"]
        if "two-sided knowledge card" not in content:
            raise AssertionError("unexpected non-card prompt")
        return json.dumps(self._cards(5))

    async def test_pregen_makes_fifteen_and_draw_consumes_without_model_call(self):
        async with self.factory() as db:
            result = await service.pregen_draw_cards(db, self.uid, self.chapter, "20261217")
            self.assertEqual(result["status"], "ready", result)
            self.assertEqual(result["generated"], 15)
            self.assertEqual(self.provider.chat.await_count, 3)
            deck = await db.scalar(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.attempt_id == result["attempt_id"]
                )
            )
            self.assertEqual(deck.status, "ready")
            self.assertEqual(len(deck.questions_json), 15)
            self.assertEqual([c["index"] for c in deck.questions_json], list(range(15)))

        async with self.factory() as db:
            attempt_id = str(uuid4())
            first = await service.start_draw(db, self.uid, self.chapter, attempt_id, "cards")
            self.assertEqual(len(first["questions"]), 5)
            self.assertFalse(first["generation"]["pending"])
            row = await db.scalar(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.attempt_id == attempt_id
                )
            )
            self.assertEqual(row.source_json["generation_model"], "pregenerated")
            self.assertEqual(self.provider.chat.await_count, 3)

        async with self.factory() as db:
            second = await service.start_draw(
                db, self.uid, self.chapter, str(uuid4()), "cards"
            )
            self.assertEqual(len(second["questions"]), 5)
            self.assertEqual(self.provider.chat.await_count, 3)

    async def test_pregen_resumes_a_partial_deck_instead_of_regenerating_it(self):
        real_chat = AsyncMock(side_effect=self._chat)
        calls = 0

        async def flaky_chat(messages, **kwargs):
            nonlocal calls
            calls += 1
            # Two batches succeed (10 cards); six further batches fail twice each.
            if calls >= 3:
                raise ValueError("transient invalid card batch")
            return await real_chat(messages, **kwargs)

        self.provider.chat = AsyncMock(side_effect=flaky_chat)
        async with self.factory() as db:
            first = await service.pregen_draw_cards(db, self.uid, self.chapter, "20261219")
            self.assertEqual(first["status"], "partial", first)
            self.assertEqual(first["generated"], 10, first)
            self.assertEqual(self.provider.chat.await_count, 8)
            deck = await db.scalar(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.attempt_id == first["attempt_id"]
                )
            )
            self.assertEqual(deck.status, "ready")
            self.assertEqual(len(deck.questions_json), 10)
            self.assertEqual(deck.error_code, "partial_generation")

        self.provider.chat = AsyncMock(side_effect=self._chat)
        async with self.factory() as db:
            second = await service.pregen_draw_cards(db, self.uid, self.chapter, "20261219")
            self.assertEqual(second["status"], "ready", second)
            self.assertEqual(second["generated"], 15, second)
            self.assertEqual(self.provider.chat.await_count, 1)
            deck = await db.scalar(
                select(ChapterQuizAttempt).where(
                    ChapterQuizAttempt.attempt_id == second["attempt_id"]
                )
            )
            self.assertEqual(deck.error_code, None)
            self.assertEqual(len(deck.questions_json), 15)

    async def test_nightly_worker_generates_active_chapter_pool(self):
        async with self.factory() as db:
            outcome = await worker.run_draw_pregen_once(
                self.factory, day="20261218"
            )
            self.assertEqual(outcome["users"], 1)
            self.assertEqual(outcome["results"][0]["status"], "ready", outcome)
            self.assertEqual(outcome["results"][0]["generated"], 15)
            chapter_id = await worker.latest_active_chapter_id(db, self.uid)
            self.assertEqual(chapter_id, self.chapter)
