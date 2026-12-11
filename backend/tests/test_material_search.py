"""Reader full-text search: literal matching, snippets, pages and ownership."""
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
from app.models.material import Material
from app.models.user import User
from app.routers import material_search
from app.services.material_search_service import search_material_content


class MaterialSearchServiceTests(unittest.TestCase):
    def test_casefold_literal_matches_offsets_and_escaped_snippets(self):
        content = "第一段 A<B。\n[第 2 页]\nAlpha alpha <script>alert(1)</script>"
        result = search_material_content(content, "alpha")

        self.assertEqual(result["query"], "alpha")
        self.assertEqual(result["total"], 2)
        self.assertFalse(result["truncated"])
        first = result["items"][0]
        self.assertEqual(first["offset"], content.casefold().find("alpha"))
        self.assertIn("<em>Alpha</em>", first["snippet"])
        self.assertEqual(first["page_no"], 2)
        self.assertNotIn("<script>", first["snippet"])
        self.assertIn("&lt;script&gt;", result["items"][1]["snippet"])

    def test_page_marker_uses_nearest_marker_before_the_hit(self):
        content = "[第 1 页]\n前面\n[第 7 页]\n目标词\n[第 9 页]\n后面"
        result = search_material_content(content, "目标词")
        self.assertEqual(result["items"][0]["page_no"], 7)

    def test_missing_page_marker_returns_none(self):
        result = search_material_content("没有页码的正文 关键词", "关键词")
        self.assertIsNone(result["items"][0]["page_no"])

    def test_empty_query_returns_empty_result_not_error(self):
        for query in ("", "   ", None):
            result = search_material_content("正文", query)
            self.assertEqual(result["total"], 0)
            self.assertEqual(result["items"], [])
            self.assertFalse(result["truncated"])

    def test_limit_is_capped_and_offset_paginates_with_truncation(self):
        content = "词" * 80
        result = search_material_content(content, "词", limit=999, offset=40)
        self.assertEqual(len(result["items"]), 40)  # capped at 50, only 40 remain
        self.assertEqual(result["total"], 80)
        self.assertEqual(result["items"][0]["index"], 40)
        self.assertFalse(result["truncated"])

        first_page = search_material_content(content, "词", limit=20, offset=0)
        self.assertEqual(len(first_page["items"]), 20)
        self.assertTrue(first_page["truncated"])
        self.assertEqual(first_page["items"][19]["index"], 19)


class MaterialSearchApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "material_search.db")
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
        app.include_router(material_search.router, prefix="/api/materials")
        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="search-owner", email="search-owner@test.local", hashed_password="hash")
            other = User(username="search-other", email="search-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            material = Material(
                user_id=owner.id,
                title="检索资料",
                file_type="md",
                content="OpenAI 与 openai\n[第 3 页]\n第二处 OpenAI",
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
        return f"/api/materials/{self.material_id}/search{suffix}"

    async def test_searches_owned_material_case_insensitively(self):
        response = await self.client.get(
            self.url("?q=openai&limit=20&offset=0"), headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["query"], "openai")
        self.assertEqual(payload["total"], 3)
        self.assertFalse(payload["truncated"])
        self.assertEqual([item["index"] for item in payload["items"]], [0, 1, 2])
        self.assertEqual([item["page_no"] for item in payload["items"]], [None, None, 3])
        self.assertIn("<em>OpenAI</em>", payload["items"][0]["snippet"])

    async def test_blank_query_returns_empty_payload(self):
        response = await self.client.get(self.url("?q=%20%20"), headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            "query": "", "total": 0, "items": [], "truncated": False,
        })

    async def test_limit_and_offset_are_applied(self):
        response = await self.client.get(
            self.url("?q=openai&limit=2&offset=1"), headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual([item["index"] for item in payload["items"]], [1, 2])
        self.assertFalse(payload["truncated"])

        first = await self.client.get(self.url("?q=openai&limit=2&offset=0"), headers=self.auth)
        self.assertTrue(first.json()["truncated"])

    async def test_foreign_or_missing_material_is_hidden(self):
        foreign = await self.client.get(self.url("?q=openai"), headers=self.other_auth)
        self.assertEqual(foreign.status_code, 404, foreign.text)

        missing = await self.client.get("/api/materials/999999/search?q=x", headers=self.auth)
        self.assertEqual(missing.status_code, 404, missing.text)
