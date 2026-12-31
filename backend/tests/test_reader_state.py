"""阅读进度 / 书签 / 批注：owner 隔离、upsert 与截断规则。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.models.material import Material
from app.models.reading_state import (  # noqa: F401
    MaterialAnnotation,
    MaterialBookmark,
    MaterialReadingProgress,
)
from app.models.user import User
from app.routers import materials


class ReaderStateApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "reader_state.db")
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
            owner = User(username="rs-owner", email="rs-owner@test.local", hashed_password="hash")
            other = User(username="rs-other", email="rs-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            material = Material(
                user_id=owner.id, title="阅读资料", file_type="md", content="第一段正文。第二段正文。"
            )
            db.add(material)
            await db.flush()
            self.material_id = int(material.id)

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
        return f"/api/materials/{self.material_id}/{suffix}"

    async def test_progress_defaults_then_upsert_and_clamp(self):
        empty = await self.client.get(self.url("progress"), headers=self.auth)
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(
            empty.json(),
            {
                "material_id": self.material_id,
                "offset": 0,
                "percent": 0.0,
                "chapter_title": None,
                "quote": None,
                "quote_prefix": None,
                "quote_suffix": None,
                "locator": None,
                "content_hash": None,
                "device_id": None,
                "mode": None,
                "updated_at": None,
            },
        )

        first = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": 120, "percent": 12.5, "chapter_title": "  第一章  "},
        )
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["offset"], 120)
        self.assertEqual(body["percent"], 12.5)
        self.assertEqual(body["chapter_title"], "第一章")
        self.assertTrue(body["updated_at"].endswith("Z"))

        second = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": 480, "percent": 63.0, "chapter_title": None},
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["offset"], 480)
        self.assertEqual(second.json()["percent"], 63.0)
        self.assertIsNone(second.json()["chapter_title"])

        clamped = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": -5, "percent": 250},
        )
        self.assertEqual(clamped.status_code, 200, clamped.text)
        self.assertEqual(clamped.json()["offset"], 0)
        self.assertEqual(clamped.json()["percent"], 100.0)

        async with self.factory() as db:
            count = await db.scalar(
                select(func.count(MaterialReadingProgress.id)).where(
                    MaterialReadingProgress.user_id == self.owner_id
                )
            )
        self.assertEqual(count, 1)

        reloaded = await self.client.get(self.url("progress"), headers=self.auth)
        self.assertEqual(reloaded.json()["percent"], 100.0)
        self.assertEqual(reloaded.json()["offset"], 0)

    async def test_progress_is_owner_scoped(self):
        await self.client.put(
            self.url("progress"), headers=self.auth, json={"offset": 10, "percent": 5}
        )
        foreign = await self.client.get(self.url("progress"), headers=self.other_auth)
        self.assertEqual(foreign.status_code, 404, foreign.text)

    async def test_bookmarks_crud_sorting_and_ownership(self):
        tail = await self.client.post(
            self.url("bookmarks"),
            headers=self.auth,
            json={"offset": 300, "percent": 70.5, "label": "末尾"},
        )
        self.assertEqual(tail.status_code, 201, tail.text)
        self.assertTrue(tail.json()["created_at"].endswith("Z"))
        head = await self.client.post(
            self.url("bookmarks"), headers=self.auth, json={"offset": 12, "percent": 3}
        )
        self.assertEqual(head.status_code, 201, head.text)
        self.assertIsNone(head.json()["label"])

        listing = await self.client.get(self.url("bookmarks"), headers=self.auth)
        self.assertEqual(listing.status_code, 200, listing.text)
        items = listing.json()["items"]
        self.assertEqual([item["offset"] for item in items], [12, 300])
        self.assertEqual(items[1]["label"], "末尾")
        self.assertEqual(sorted(items[0].keys()), sorted(
            [
                "id",
                "offset",
                "percent",
                "label",
                "chapter_title",
                "quote",
                "locator",
                "quote_prefix",
                "quote_suffix",
                "content_hash",
                "created_at",
            ]
        ))

        foreign_list = await self.client.get(self.url("bookmarks"), headers=self.other_auth)
        self.assertEqual(foreign_list.status_code, 404, foreign_list.text)

        bookmark_id = head.json()["id"]
        foreign_delete = await self.client.delete(
            f"/api/materials/bookmarks/{bookmark_id}", headers=self.other_auth
        )
        self.assertEqual(foreign_delete.status_code, 404, foreign_delete.text)

        removed = await self.client.delete(
            f"/api/materials/bookmarks/{bookmark_id}", headers=self.auth
        )
        self.assertEqual(removed.status_code, 204, removed.text)
        remaining = (await self.client.get(self.url("bookmarks"), headers=self.auth)).json()[
            "items"
        ]
        self.assertEqual([item["id"] for item in remaining], [tail.json()["id"]])

        missing = await self.client.delete(
            f"/api/materials/bookmarks/{bookmark_id}", headers=self.auth
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    async def test_bookmark_label_is_truncated(self):
        response = await self.client.post(
            self.url("bookmarks"),
            headers=self.auth,
            json={"offset": 1, "percent": 1, "label": "签" * 260},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(len(response.json()["label"]), 200)

    async def test_annotations_crud_sorting_and_ownership(self):
        later = await self.client.post(
            self.url("annotations"),
            headers=self.auth,
            json={
                "quote": "第二段正文。",
                "start_offset": 40,
                "end_offset": 46,
                "body": "后半段更重要",
                "color": "blue",
            },
        )
        self.assertEqual(later.status_code, 201, later.text)
        self.assertEqual(later.json()["color"], "blue")
        self.assertTrue(later.json()["updated_at"].endswith("Z"))

        earlier = await self.client.post(
            self.url("annotations"),
            headers=self.auth,
            json={"quote": "第一段正文。", "start_offset": 0, "end_offset": 6, "body": "开头"},
        )
        self.assertEqual(earlier.status_code, 201, earlier.text)
        self.assertEqual(earlier.json()["color"], "amber")

        listing = await self.client.get(self.url("annotations"), headers=self.auth)
        self.assertEqual(listing.status_code, 200, listing.text)
        items = listing.json()["items"]
        self.assertEqual([item["start_offset"] for item in items], [0, 40])
        self.assertEqual(
            sorted(items[0].keys()),
            sorted(
                [
                    "id",
                    "quote",
                    "start_offset",
                    "end_offset",
                    "body",
                    "color",
                    "chapter_title",
                    "locator",
                    "quote_prefix",
                    "quote_suffix",
                    "content_hash",
                    "created_at",
                    "updated_at",
                ]
            ),
        )

        foreign_list = await self.client.get(self.url("annotations"), headers=self.other_auth)
        self.assertEqual(foreign_list.status_code, 404, foreign_list.text)

        annotation_id = earlier.json()["id"]
        patched = await self.client.patch(
            f"/api/materials/annotations/{annotation_id}",
            headers=self.auth,
            json={"body": "开头（已改）", "color": "rose"},
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["body"], "开头（已改）")
        self.assertEqual(patched.json()["color"], "rose")

        foreign_patch = await self.client.patch(
            f"/api/materials/annotations/{annotation_id}",
            headers=self.other_auth,
            json={"body": "steal"},
        )
        self.assertEqual(foreign_patch.status_code, 404, foreign_patch.text)

        foreign_delete = await self.client.delete(
            f"/api/materials/annotations/{annotation_id}", headers=self.other_auth
        )
        self.assertEqual(foreign_delete.status_code, 404, foreign_delete.text)

        removed = await self.client.delete(
            f"/api/materials/annotations/{annotation_id}", headers=self.auth
        )
        self.assertEqual(removed.status_code, 204, removed.text)
        remaining = (await self.client.get(self.url("annotations"), headers=self.auth)).json()[
            "items"
        ]
        self.assertEqual([item["id"] for item in remaining], [later.json()["id"]])

    async def test_annotation_quote_and_body_are_truncated(self):
        response = await self.client.post(
            self.url("annotations"),
            headers=self.auth,
            json={"quote": "字" * 2500, "body": "注" * 6000},
        )
        self.assertEqual(response.status_code, 201, response.text)
        row = response.json()
        self.assertEqual(len(row["quote"]), 2000)
        self.assertEqual(len(row["body"]), 5000)
        self.assertEqual(row["start_offset"], -1)
        self.assertEqual(row["end_offset"], -1)

    async def test_progress_keeps_anchor_and_sanitises_hash(self):
        saved = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={
                "offset": 40,
                "percent": 33.3,
                "chapter_title": "第二章",
                "quote": "  第二段正文。  ",
                "quote_prefix": "第一段。",
                "quote_suffix": "结尾",
                "content_hash": "ABCDEF0123456789",
                "device_id": "  phone-abc  ",
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        body = saved.json()
        self.assertEqual(body["quote"], "第二段正文。")
        self.assertEqual(body["quote_prefix"], "第一段。")
        self.assertEqual(body["content_hash"], "abcdef0123456789")
        self.assertEqual(body["device_id"], "phone-abc")

        reloaded = (await self.client.get(self.url("progress"), headers=self.auth)).json()
        self.assertEqual(reloaded["quote"], "第二段正文。")
        self.assertEqual(reloaded["content_hash"], "abcdef0123456789")

        dirty = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={
                "offset": 10,
                "percent": 8,
                "quote": "句" * 400,
                "content_hash": "not-a-hash!!",
                "device_id": "",
            },
        )
        self.assertEqual(dirty.status_code, 200, dirty.text)
        self.assertEqual(len(dirty.json()["quote"]), 240)
        self.assertIsNone(dirty.json()["content_hash"])
        self.assertIsNone(dirty.json()["device_id"])

    async def test_progress_records_reading_mode(self):
        """PDF 模式把页码写在 offset；text 模式写字符偏移；未知模式被丢弃。"""
        pdf_saved = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": 42, "percent": 31.5, "mode": "pdf", "device_id": "tablet-1"},
        )
        self.assertEqual(pdf_saved.status_code, 200, pdf_saved.text)
        self.assertEqual(pdf_saved.json()["mode"], "pdf")
        self.assertEqual(pdf_saved.json()["offset"], 42)

        reloaded = (await self.client.get(self.url("progress"), headers=self.auth)).json()
        self.assertEqual(reloaded["mode"], "pdf")
        self.assertEqual(reloaded["offset"], 42)

        text_saved = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": 1200, "percent": 44, "mode": "text"},
        )
        self.assertEqual(text_saved.status_code, 200, text_saved.text)
        self.assertEqual(text_saved.json()["mode"], "text")
        self.assertEqual(text_saved.json()["offset"], 1200)

        unknown = await self.client.put(
            self.url("progress"),
            headers=self.auth,
            json={"offset": 1, "percent": 1, "mode": "epub-ish"},
        )
        self.assertEqual(unknown.status_code, 200, unknown.text)
        self.assertIsNone(unknown.json()["mode"])

    async def test_bookmark_and_annotation_store_chapter_context(self):
        bookmark = await self.client.post(
            self.url("bookmarks"),
            headers=self.auth,
            json={
                "offset": 40,
                "percent": 33,
                "label": "重点句",
                "chapter_title": " 第二章 ",
                "quote": "第二段正文。",
                "quote_prefix": "第一段。",
                "content_hash": "abc123",
            },
        )
        self.assertEqual(bookmark.status_code, 201, bookmark.text)
        self.assertEqual(bookmark.json()["chapter_title"], "第二章")
        self.assertEqual(bookmark.json()["quote"], "第二段正文。")
        self.assertEqual(bookmark.json()["content_hash"], "abc123")

        annotation = await self.client.post(
            self.url("annotations"),
            headers=self.auth,
            json={
                "quote": "第二段正文。",
                "start_offset": 40,
                "end_offset": 46,
                "body": "要回看",
                "chapter_title": "第二章",
                "quote_prefix": "第一段。",
                "quote_suffix": "结尾",
                "content_hash": "abc123",
            },
        )
        self.assertEqual(annotation.status_code, 201, annotation.text)
        listed = (await self.client.get(self.url("annotations"), headers=self.auth)).json()[
            "items"
        ]
        self.assertEqual(listed[0]["chapter_title"], "第二章")
        self.assertEqual(listed[0]["quote_prefix"], "第一段。")
        self.assertEqual(listed[0]["quote_suffix"], "结尾")

    async def test_highlight_inside_existing_range_is_reused(self):
        wide = await self.client.post(
            self.url("highlights"),
            headers=self.auth,
            json={"quote": "第一段正文。第二段", "start_offset": 0, "end_offset": 9},
        )
        self.assertEqual(wide.status_code, 201, wide.text)
        narrow = await self.client.post(
            self.url("highlights"),
            headers=self.auth,
            json={"quote": "第一段", "start_offset": 1, "end_offset": 4},
        )
        self.assertIn(narrow.status_code, (200, 201), narrow.text)
        self.assertEqual(narrow.json()["id"], wide.json()["id"])

        listing = (await self.client.get(self.url("highlights"), headers=self.auth)).json()[
            "items"
        ]
        self.assertEqual(len(listing), 1)

    async def test_missing_material_is_hidden_for_all_endpoints(self):
        for method, suffix, payload in (
            ("get", "progress", None),
            ("put", "progress", {"offset": 1, "percent": 1}),
            ("get", "bookmarks", None),
            ("post", "bookmarks", {"offset": 1, "percent": 1}),
            ("get", "annotations", None),
            ("post", "annotations", {"quote": "x", "body": "y"}),
        ):
            request = getattr(self.client, method)
            kwargs = {"headers": self.auth}
            if payload is not None:
                kwargs["json"] = payload
            response = await request("/api/materials/999999/" + suffix, **kwargs)
            self.assertEqual(response.status_code, 404, f"{method} {suffix}: {response.text}")
