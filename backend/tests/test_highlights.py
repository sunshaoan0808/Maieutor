"""Persistent reader highlights: ownership, idempotency and CRUD."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.models.highlight import MaterialHighlight  # noqa: F401
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers import materials


class HighlightApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "highlights.db")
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

        app = FastAPI()
        app.include_router(materials.router, prefix="/api/materials")
        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="hl-owner", email="hl-owner@test.local", hashed_password="hash")
            other = User(username="hl-other", email="hl-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            material = Material(
                user_id=owner.id, title="高亮资料", file_type="md", content="第一段正文。第二段正文。"
            )
            db.add(material)
            await db.flush()
            self.material_id = int(material.id)
            chapter = Chapter(material_id=material.id, title="第一章", content="章节正文。")
            db.add(chapter)
            await db.flush()
            self.chapter_id = int(chapter.id)

        self.auth = self.headers(self.owner_id)
        self.other_auth = self.headers(self.other_id)

    def headers(self, user_id: int) -> dict:
        return {
            "Authorization": "Bearer "
            + create_access_token({"sub": str(user_id), "token_version": 0})
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def url(self, suffix: str = "") -> str:
        return f"/api/materials/{self.material_id}/highlights{suffix}"

    async def create(self, **overrides):
        body = {
            "quote": "第一段正文。",
            "start_offset": 0,
            "end_offset": 6,
            "color": "amber",
            "chapter_id": self.chapter_id,
            **overrides,
        }
        return await self.client.post(self.url(), headers=self.auth, json=body)

    async def test_create_list_update_delete_and_idempotent_offsets(self):
        first = await self.create()
        self.assertEqual(first.status_code, 201, first.text)
        row = first.json()
        self.assertEqual(row["quote"], "第一段正文。")
        self.assertEqual(row["start_offset"], 0)
        self.assertEqual(row["end_offset"], 6)
        self.assertEqual(row["color"], "amber")
        self.assertEqual(row["chapter_id"], self.chapter_id)
        self.assertTrue(row["created_at"].endswith("Z"))
        self.assertIsNone(row["note"])

        duplicate = await self.create(quote="重复也应命中同一条")
        self.assertEqual(duplicate.status_code, 201, duplicate.text)
        self.assertEqual(duplicate.json()["id"], row["id"])

        second = await self.create(quote="第二段正文。", start_offset=7, end_offset=13)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertNotEqual(second.json()["id"], row["id"])

        listing = await self.client.get(self.url(), headers=self.auth)
        self.assertEqual(listing.status_code, 200, listing.text)
        items = listing.json()["items"]
        self.assertEqual([item["start_offset"] for item in items], [0, 7])
        self.assertEqual(items[0]["id"], row["id"])

        patched = await self.client.patch(
            f"/api/materials/highlights/{row['id']}",
            headers=self.auth,
            json={"color": "amber", "note": "复习用"},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["note"], "复习用")

        removed = await self.client.delete(
            f"/api/materials/highlights/{row['id']}", headers=self.auth
        )
        self.assertEqual(removed.status_code, 204, removed.text)
        remaining = (await self.client.get(self.url(), headers=self.auth)).json()["items"]
        self.assertEqual([item["id"] for item in remaining], [second.json()["id"]])

    async def test_other_users_cannot_read_or_mutate(self):
        created = await self.create()
        highlight_id = created.json()["id"]

        foreign_list = await self.client.get(self.url(), headers=self.other_auth)
        self.assertEqual(foreign_list.status_code, 404, foreign_list.text)

        patch_foreign = await self.client.patch(
            f"/api/materials/highlights/{highlight_id}",
            headers=self.other_auth,
            json={"note": "steal"},
        )
        self.assertEqual(patch_foreign.status_code, 404, patch_foreign.text)

        delete_foreign = await self.client.delete(
            f"/api/materials/highlights/{highlight_id}", headers=self.other_auth
        )
        self.assertEqual(delete_foreign.status_code, 404, delete_foreign.text)

        owner_list = await self.client.get(self.url(), headers=self.auth)
        self.assertEqual([item["id"] for item in owner_list.json()["items"]], [highlight_id])

    async def test_quote_is_truncated_and_offsets_default_to_minus_one(self):
        response = await self.client.post(
            self.url(),
            headers=self.auth,
            json={"quote": "字" * 2500},
        )
        self.assertEqual(response.status_code, 201, response.text)
        row = response.json()
        self.assertEqual(len(row["quote"]), 2000)
        self.assertEqual(row["start_offset"], -1)
        self.assertEqual(row["end_offset"], -1)

    async def test_missing_or_foreign_material_is_hidden(self):
        missing = await self.client.get("/api/materials/999999/highlights", headers=self.auth)
        self.assertEqual(missing.status_code, 404, missing.text)

    async def test_chapter_must_belong_to_the_material(self):
        response = await self.create(chapter_id=999999)
        self.assertEqual(response.status_code, 404, response.text)

    async def test_locator_round_trips_and_is_optional(self):
        """EPUB/PDF 画布用 locator 定位，字符偏移留给文字重排视图。"""
        cfi = '{"v":1,"k":"epub","s":3,"c":"epubcfi(/6/8!/4/2,/1:0,/1:12)"}'
        created = await self.create(
            quote="EPUB 里的一句话。", start_offset=-1, end_offset=-1, locator=cfi
        )
        self.assertEqual(created.status_code, 201, created.text)
        row = created.json()
        self.assertEqual(row["locator"], cfi)
        self.assertEqual(row["start_offset"], -1)

        legacy = await self.create(quote="纯文字视图的一句话。", start_offset=1, end_offset=9)
        self.assertEqual(legacy.status_code, 201, legacy.text)
        self.assertIsNone(legacy.json()["locator"])

        listing = await self.client.get(self.url(), headers=self.auth)
        by_quote = {item["quote"]: item for item in listing.json()["items"]}
        self.assertEqual(by_quote["EPUB 里的一句话。"]["locator"], cfi)
        self.assertIsNone(by_quote["纯文字视图的一句话。"]["locator"])

    async def test_locator_longer_than_column_is_rejected(self):
        """超长 locator 宁可 422 拒掉，也不要静默截断成错位置。"""
        created = await self.create(quote="超长定位。", locator="x" * 4000)
        self.assertEqual(created.status_code, 422, created.text)
