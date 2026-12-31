"""阅读统计：心跳续接、按本地日聚合、连续天数与鉴权隔离。"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.models.coach import CoachPreference
from app.models.material import Material
from app.models.reading_session import ReadingSession
from app.models.user import User
from app.routers import reading_stats


NOW = datetime(2026, 9, 28, 1)  # 上海时间 09:00，本地日从 UTC 前一天 16:00 起算。


class ReadingStatsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "reading_stats.db")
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
        app.include_router(reading_stats.router)
        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="stats-owner", email="stats-owner@test.local", hashed_password="hash")
            other = User(username="stats-other", email="stats-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            db.add(CoachPreference(user_id=self.owner_id, time_zone="Asia/Shanghai"))
            material = Material(
                user_id=owner.id, title="统计资料", file_type="md", content="正文"
            )
            other_material = Material(
                user_id=other.id, title="别人的资料", file_type="md", content="正文"
            )
            db.add_all([material, other_material])
            await db.flush()
            self.material_id = int(material.id)
            self.other_material_id = int(other_material.id)
            second = Material(
                user_id=owner.id, title="第二份资料", file_type="md", content="正文"
            )
            db.add(second)
            await db.flush()
            self.second_material_id = int(second.id)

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

    async def _session_count(self) -> int:
        async with self.factory() as db:
            return int(
                await db.scalar(select(func.count()).select_from(ReadingSession)) or 0
            )

    async def _add_session(self, *, started_at: datetime, seconds: int, material_id: int | None = None):
        async with self.factory() as db:
            db.add(
                ReadingSession(
                    user_id=self.owner_id,
                    material_id=material_id or self.material_id,
                    mode="text",
                    started_at=started_at,
                    ended_at=started_at + timedelta(seconds=seconds),
                    duration_seconds=seconds,
                )
            )
            await db.commit()

    async def test_heartbeat_creates_continues_and_switches_material(self):
        first = await self.client.post(
            "/api/reading/heartbeat",
            headers=self.auth,
            json={"material_id": self.material_id, "seconds": 30, "mode": "text"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["duration_seconds"], 30)
        self.assertTrue(first.json()["started_at"].endswith("Z"))
        self.assertTrue(first.json()["ended_at"].endswith("Z"))

        second = await self.client.post(
            "/api/reading/heartbeat",
            headers=self.auth,
            json={"material_id": self.material_id, "seconds": 20},
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["duration_seconds"], 50)
        self.assertEqual(second.json()["started_at"], first.json()["started_at"])
        self.assertEqual(await self._session_count(), 1)

        switched = await self.client.post(
            "/api/reading/heartbeat",
            headers=self.auth,
            json={"material_id": self.second_material_id, "seconds": 10},
        )
        self.assertEqual(switched.status_code, 200, switched.text)
        self.assertEqual(switched.json()["duration_seconds"], 10)
        self.assertEqual(await self._session_count(), 2)

    async def test_heartbeat_rejects_out_of_range_seconds(self):
        for seconds in (0, 181):
            response = await self.client.post(
                "/api/reading/heartbeat",
                headers=self.auth,
                json={"material_id": self.material_id, "seconds": seconds},
            )
            self.assertEqual(response.status_code, 422, response.text)

    async def test_stats_aggregates_local_day_boundary_and_streak(self):
        await self._add_session(started_at=datetime(2026, 9, 27, 16, 30), seconds=15)
        await self._add_session(started_at=datetime(2026, 9, 27, 17, 0), seconds=60)
        await self._add_session(started_at=datetime(2026, 9, 28, 2, 0), seconds=120)
        await self._add_session(started_at=datetime(2026, 9, 27, 2, 0), seconds=30)
        await self._add_session(started_at=datetime(2026, 9, 26, 2, 0), seconds=40)

        with patch("app.services.reading_stats_service.utc_now_db", return_value=NOW):
            response = await self.client.get(
                "/api/reading/stats?days=7", headers=self.auth
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["days"], 7)
        self.assertEqual(body["time_zone"], "Asia/Shanghai")
        self.assertEqual(body["today_seconds"], 195)
        self.assertEqual(body["window_seconds"], 265)
        self.assertEqual(body["streak_days"], 3)
        self.assertEqual(body["peak_hour"], 10)
        self.assertEqual(len(body["hourly"]), 24)
        self.assertEqual(body["hourly"][0], 15)
        self.assertEqual(body["hourly"][1], 60)
        self.assertEqual(body["hourly"][10], 190)
        self.assertEqual(len(body["daily"]), 7)
        self.assertEqual(body["daily"][0], {"date": "2026-09-22", "seconds": 0})
        self.assertEqual(body["daily"][-3], {"date": "2026-09-26", "seconds": 40})
        self.assertEqual(body["daily"][-2], {"date": "2026-09-27", "seconds": 30})
        self.assertEqual(body["daily"][-1], {"date": "2026-09-28", "seconds": 195})

    async def test_streak_has_one_day_grace_when_today_is_empty(self):
        await self._add_session(started_at=datetime(2026, 9, 27, 2, 0), seconds=30)
        await self._add_session(started_at=datetime(2026, 9, 26, 2, 0), seconds=40)

        with patch("app.services.reading_stats_service.utc_now_db", return_value=NOW):
            response = await self.client.get(
                "/api/reading/stats?days=7", headers=self.auth
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["today_seconds"], 0)
        self.assertEqual(body["streak_days"], 2)

    async def test_empty_stats_are_zero_filled(self):
        with patch("app.services.reading_stats_service.utc_now_db", return_value=NOW):
            response = await self.client.get(
                "/api/reading/stats?days=5", headers=self.auth
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["today_seconds"], 0)
        self.assertEqual(body["window_seconds"], 0)
        self.assertEqual(body["streak_days"], 0)
        self.assertIsNone(body["peak_hour"])
        self.assertEqual(body["hourly"], [0] * 24)
        self.assertEqual(len(body["daily"]), 5)
        self.assertEqual(body["daily"][0]["date"], "2026-09-24")
        self.assertTrue(all(item["seconds"] == 0 for item in body["daily"]))

    async def test_requires_login_and_rejects_foreign_material(self):
        unauthorized = await self.client.get("/api/reading/stats")
        self.assertEqual(unauthorized.status_code, 401)
        unauthorized_post = await self.client.post(
            "/api/reading/heartbeat",
            json={"material_id": self.material_id, "seconds": 10},
        )
        self.assertEqual(unauthorized_post.status_code, 401)

        foreign = await self.client.post(
            "/api/reading/heartbeat",
            headers=self.auth,
            json={"material_id": self.other_material_id, "seconds": 10},
        )
        self.assertEqual(foreign.status_code, 404, foreign.text)
        self.assertEqual(await self._session_count(), 0)


if __name__ == "__main__":
    unittest.main()
