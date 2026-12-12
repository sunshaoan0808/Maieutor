"""知识海报路由：缓存命中、章节越界、越权 404、缺文件 404。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - 注册全部表
from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.material import Material
from app.models.user import User
from app.routers.posters import router as poster_router
from app.services import poster_service


class StubProvider:
    model = "poster-stub"

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        return json.dumps(
            {
                "title": "第一章 绪论",
                "points": ["要点一：控制温度", "要点二：控制压力", "要点三：控制时间"],
                "terms": [{"term": "温度", "desc": "决定反应速率的关键参数"}],
            },
            ensure_ascii=False,
        )


CONTENT = (
    "第一章 绪论\n" + "甲" * 320
    + "\n第二章 工艺\n" + "乙" * 320
)


class PosterRouterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "poster.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(poster_router)
        factory = self.factory

        async def db_dep():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return SimpleNamespace(id=x_user)

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="poster-owner", email="poster-owner@example.test", hashed_password="hash")
            other = User(username="poster-other", email="poster-other@example.test", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id
            mine = Material(user_id=owner.id, title="SMT 教材", content=CONTENT, file_type="md")
            foreign = Material(user_id=other.id, title="别人的书", content=CONTENT, file_type="md")
            db.add_all([mine, foreign])
            await db.flush()
            self.material = mine.id
            self.foreign_material = foreign.id

        self.headers = {"x-user": str(self.uid)}
        self.dir_patch = patch.object(poster_service, "get_data_dir", return_value=self.data_dir)
        self.dir_patch.start()
        self.provider_patch = patch.object(
            AIProviderFactory, "create_provider", new=AsyncMock(return_value=StubProvider())
        )
        self.provider_patch.start()

    async def asyncTearDown(self):
        self.provider_patch.stop()
        self.dir_patch.stop()
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def post(self, section: int, material_id: int | None = None, headers=None):
        return await self.client.post(
            f"/api/materials/{material_id or self.material}/poster?section={section}",
            headers=headers or self.headers,
        )

    async def get(self, section: int, material_id: int | None = None, headers=None):
        return await self.client.get(
            f"/api/materials/{material_id or self.material}/poster?section={section}",
            headers=headers or self.headers,
        )

    async def test_cached_true_on_second_request_and_get_serves_png(self):
        first = await self.post(1)
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertFalse(body["cached"])
        self.assertEqual(body["width"], 1080)
        self.assertEqual(body["height"], 1440)
        self.assertEqual(body["url"], f"/api/materials/{self.material}/poster?section=1")

        second = await self.post(1)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["cached"])

        image = await self.get(1)
        self.assertEqual(image.status_code, 200, image.text)
        self.assertEqual(image.headers["content-type"], "image/png")
        self.assertEqual(image.content[:8], b"\x89PNG\r\n\x1a\n")

    async def test_section_out_of_range_returns_400(self):
        response = await self.post(99)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("越界", response.json()["detail"])

    async def test_foreign_material_returns_404(self):
        response = await self.post(1, material_id=self.foreign_material)
        self.assertEqual(response.status_code, 404, response.text)

    async def test_get_missing_file_returns_404(self):
        response = await self.get(2)
        self.assertEqual(response.status_code, 404, response.text)
        self.assertIn("尚未生成", response.json()["detail"])

    async def test_sections_endpoint_matches_poster_numbering(self):
        response = await self.client.get(
            f"/api/materials/{self.material}/poster/sections", headers=self.headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["available"])
        indexes = [row["index"] for row in body["sections"]]
        self.assertEqual(indexes, sorted(indexes))
        self.assertEqual(indexes[0], 1)
        # 章节表里最后一章的序号必须就是海报路由能接受的边界
        last = indexes[-1]
        self.assertEqual((await self.post(last)).status_code, 200)
        self.assertEqual((await self.post(last + 1)).status_code, 400)
        self.assertTrue(all(row["title"] for row in body["sections"]))
        self.assertTrue(all(row["chars"] > 0 for row in body["sections"]))

    async def test_sections_endpoint_rejects_foreign_material(self):
        response = await self.client.get(
            f"/api/materials/{self.foreign_material}/poster/sections", headers=self.headers
        )
        self.assertEqual(response.status_code, 404, response.text)
