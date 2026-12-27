"""Material translation button backend: source pick, chunking, cache, SSE."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.material import Chapter, Material
from app.models.note import Note
from app.models.user import User
from app.routers.material_translation import router  # noqa: F401 - registration smoke
from app.services.material_translation_service import (
    TranslationChunk,
    TranslationResult,
    TranslationSegment,
    _note_tags,
    build_chunks,
    load_translation_source,
    run_translation,
    source_fingerprint,
)


class FakeAI:
    def __init__(self):
        self.calls: list[dict] = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        return f"中文译文第{len(self.calls)}段"


class TranslationHelpersTests(unittest.TestCase):
    def test_build_chunks_splits_long_text_and_keeps_heading_once(self):
        paragraphs = ["A" * 350, "B" * 350, "C" * 350]
        chunks = build_chunks([TranslationSegment(title="第一章", text="\n\n".join(paragraphs))], max_chars=500)
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0].heading, "第一章")
        self.assertIsNone(chunks[1].heading)
        self.assertEqual(chunks[2].body, "C" * 350)

    def test_source_fingerprint_ignores_whitespace_only_changes(self):
        self.assertEqual(source_fingerprint("A  B\nC"), source_fingerprint("A B C"))
        self.assertNotEqual(source_fingerprint("A B C"), source_fingerprint("A B D"))


class TranslationServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_load_source_uses_leaf_chapters_not_parent_duplicate(self):
        temp = tempfile.TemporaryDirectory()
        engine = create_async_engine("sqlite+aiosqlite:///" + str(Path(temp.name) / "t.db"))
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory.begin() as db:
            material = Material(user_id=1, title="Paper", content="short parent", file_type="pdf")
            db.add(material)
            await db.flush()
            parent = Chapter(material_id=material.id, title="Part 1", content="parent duplicate " * 50, order_index=0, page_start=1, page_end=10)
            db.add(parent)
            await db.flush()
            db.add_all(
                [
                    Chapter(material_id=material.id, parent_id=parent.id, title="1.1 Intro", content="leaf one " * 50, order_index=1, page_start=1, page_end=5),
                    Chapter(material_id=material.id, parent_id=parent.id, title="1.2 Methods", content="leaf two " * 50, order_index=2, page_start=6, page_end=10),
                ]
            )
            await db.flush()
            source = await load_translation_source(db, material)
        await engine.dispose()
        temp.cleanup()
        self.assertEqual([segment.title for segment in source.segments], ["1.1 Intro", "1.2 Methods"])
        self.assertNotIn("parent duplicate", source.text)

    async def test_run_translation_streams_chunks_and_reports_progress(self):
        ai = FakeAI()
        seen_chunks: list[tuple[int, str]] = []
        seen_progress: list[tuple[int, int]] = []

        async def on_chunk(index: int, content: str):
            seen_chunks.append((index, content))

        async def on_progress(done: int, total: int):
            seen_progress.append((done, total))

        chunks = build_chunks([TranslationSegment(title="第一章", text="English paragraph one.\n\nEnglish paragraph two.")])
        result = await run_translation(ai=ai, chunks=chunks, on_chunk=on_chunk, progress=on_progress)
        self.assertEqual(result.chunks, 1)
        self.assertIn("## 第一章", result.content)
        self.assertEqual(len(ai.calls), 1)
        self.assertEqual(seen_chunks[0][0], 1)
        self.assertEqual(seen_progress, [(1, 1)])

    async def test_run_translation_parallel_keeps_source_order(self):
        class DelayedAI:
            async def chat(self, **kwargs):
                body = kwargs["messages"][0]["content"]
                if "SECOND" in body:
                    await asyncio.sleep(0.02)
                elif "FIRST" in body:
                    await asyncio.sleep(0.04)
                else:
                    await asyncio.sleep(0.01)
                return "译文-" + body

        chunks = [
            TranslationChunk(index=0, label="A", body="FIRST", heading="A"),
            TranslationChunk(index=1, label="B", body="SECOND"),
            TranslationChunk(index=2, label="C", body="THIRD"),
        ]
        seen: list[int] = []

        async def on_chunk(index: int, content: str):
            seen.append(index)

        result = await run_translation(ai=DelayedAI(), chunks=chunks, on_chunk=on_chunk)
        self.assertEqual(seen, [1, 2, 3])
        self.assertLess(result.content.index("FIRST"), result.content.index("SECOND"))
        self.assertLess(result.content.index("SECOND"), result.content.index("THIRD"))
        self.assertTrue(result.content.startswith("## A"))


class TranslationApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "translation.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def get_db_override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        async with self.factory.begin() as db:
            owner = User(username="tr-owner", email="tr-owner@test.dev", hashed_password="hash")
            other = User(username="tr-other", email="tr-other@test.dev", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user_id, self.other_id = owner.id, other.id
            self.material = Material(
                user_id=owner.id,
                title="Gold Embrittlement Paper",
                content="English body about gold thickness and solder joints.",
                file_type="pdf",
            )
            db.add(self.material)
            await db.flush()
            old_hash = source_fingerprint("outdated source")
            self.note = Note(
                user_id=owner.id,
                material_id=self.material.id,
                title="《Gold Embrittlement Paper》中文翻译",
                content="旧译文",
                note_type="translation",
                tags=_note_tags(old_hash, TranslationResult(content="旧译文", chunks=1, calls=1)),
            )
            db.add(self.note)
            await db.flush()
            self.material_id = self.material.id
        self.auth = self._headers(self.user_id)
        self.other_auth = self._headers(self.other_id)

    def _headers(self, uid: int) -> dict[str, str]:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(uid), "token_version": 0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_cache_marks_stale_and_hides_from_other_user(self):
        response = await self.client.get(f"/api/materials/{self.material_id}/translation", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["content"], "旧译文")
        self.assertTrue(body["stale"])
        self.assertTrue(body["created_at"].endswith("Z"))

        hidden = await self.client.get(
            f"/api/materials/{self.material_id}/translation", headers=self.other_auth
        )
        self.assertEqual(hidden.status_code, 404)

    async def test_post_streams_translation_and_reuses_cache(self):
        fake = FakeAI()
        with patch(
            "app.routers.material_translation.AIProviderFactory.create_provider",
            new=AsyncMock(return_value=fake),
        ):
            response = await self.client.post(
                f"/api/materials/{self.material_id}/translation", headers=self.auth
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("text/event-stream", response.headers["content-type"])
        events = []
        for block in response.text.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("data: ") and line[6:] != "[DONE]":
                    events.append(json.loads(line[6:]))
        types = [event["type"] for event in events]
        self.assertIn("start", types)
        self.assertIn("progress", types)
        self.assertIn("chunk", types)
        self.assertIn("final", types)
        final = next(event for event in events if event["type"] == "final")
        self.assertIn("中文译文", final["content"])

        cached = await self.client.get(f"/api/materials/{self.material_id}/translation", headers=self.auth)
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(cached.json()["content"], final["content"])
        self.assertFalse(cached.json()["stale"])
        async with self.factory() as db:
            notes = (
                await db.execute(
                    select(Note).where(
                        Note.user_id == self.user_id,
                        Note.material_id == self.material_id,
                        Note.note_type == "translation",
                    )
                )
            ).scalars().all()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].content, final["content"])
