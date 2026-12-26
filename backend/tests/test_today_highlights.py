"""Today highlights review: ownership, ordering, limit and empty contract."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.models.highlight import MaterialHighlight
from app.models.material import Material
from app.models.user import User
from app.routers import today as today_router


class TodayHighlightsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "today-highlights.db")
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
        app.include_router(today_router.router, prefix="/api/today")
        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="today-hl-owner", email="today-hl-owner@test.local", hashed_password="hash")
            other = User(username="today-hl-other", email="today-hl-other@test.local", hashed_password="hash")
            empty = User(username="today-hl-empty", email="today-hl-empty@test.local", hashed_password="hash")
            db.add_all([owner, other, empty])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            self.empty_id = int(empty.id)
            material = Material(user_id=owner.id, title="SMT 教材", file_type="md", content="正文")
            other_material = Material(user_id=other.id, title="别人的资料", file_type="md", content="正文")
            db.add_all([material, other_material])
            await db.flush()
            self.material_id = int(material.id)
            self.other_material_id = int(other_material.id)
            db.add_all([
                MaterialHighlight(
                    user_id=owner.id, material_id=material.id, quote="最早",
                    start_offset=0, end_offset=2, color="amber",
                    created_at=datetime(2026, 12, 20, 10, 0, 0),
                ),
                MaterialHighlight(
                    user_id=owner.id, material_id=material.id, quote="第二早",
                    start_offset=3, end_offset=5, color="blue", note="批注",
                    created_at=datetime(2026, 12, 21, 10, 0, 0),
                ),
                MaterialHighlight(
                    user_id=owner.id, material_id=material.id, quote="最新",
                    start_offset=6, end_offset=8, color="amber",
                    created_at=datetime(2026, 12, 22, 10, 0, 0),
                ),
                MaterialHighlight(
                    user_id=other.id, material_id=other_material.id, quote="别人的高亮",
                    start_offset=0, end_offset=3, color="amber",
                    created_at=datetime(2026, 12, 23, 10, 0, 0),
                ),
            ])

        self.auth = self.headers(self.owner_id)
        self.other_auth = self.headers(self.other_id)
        self.empty_auth = self.headers(self.empty_id)

    def headers(self, user_id: int) -> dict:
        return {
            "Authorization": "Bearer "
            + create_access_token({"sub": str(user_id), "token_version": 0})
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_returns_only_own_highlights_newest_first_with_title(self):
        response = await self.client.get("/api/today/highlights?limit=2", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["total"], 3)
        self.assertEqual([item["quote"] for item in payload["items"]], ["最新", "第二早"])
        self.assertEqual(payload["items"][0]["material_title"], "SMT 教材")
        self.assertEqual(payload["items"][0]["material_id"], self.material_id)
        self.assertTrue(payload["items"][0]["created_at"].endswith("Z"))
        self.assertEqual(payload["items"][1]["note"], "批注")
        self.assertFalse(any(item["quote"] == "别人的高亮" for item in payload["items"]))

    async def test_limit_defaults_to_five_and_default_order(self):
        response = await self.client.get("/api/today/highlights", headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["items"]), 3)
        self.assertEqual(payload["total"], 3)
        self.assertEqual([item["quote"] for item in payload["items"]], ["最新", "第二早", "最早"])

    async def test_empty_user_gets_empty_items_and_zero_total(self):
        response = await self.client.get("/api/today/highlights", headers=self.empty_auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"items": [], "total": 0})

    async def test_requires_authentication(self):
        response = await self.client.get("/api/today/highlights")
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
