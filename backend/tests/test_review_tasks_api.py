"""复习任务 API：首次复习的调度必须与新卡一致。

通过 ASGI 内存传输直连真实 FastAPI 应用，只把数据库替换为独立 SQLite 测试库。
"""
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_db
from app.main import app
from app.models.material import Chapter, Material
from app.models.goal import Goal, Task


class ReviewTasksApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "review.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)
        sessionmaker = self.sessionmaker

        async def _override_get_db():
            async with sessionmaker() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = _override_get_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def _login(self) -> dict:
        credentials = {"username": "review_user", "password": "review-pass-123"}
        register = await self.client.post(
            "/api/auth/register",
            json={**credentials, "email": "review_user@example.com"},
        )
        self.assertEqual(register.status_code, 200, register.text)
        login = await self.client.post("/api/auth/login", data=credentials)
        self.assertEqual(login.status_code, 200, login.text)
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    async def _chapter_tasks(self, headers: dict) -> list[dict]:
        response = await self.client.get(
            "/api/review/tasks", params={"scope": "all", "item_type": "chapter"}, headers=headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_first_review_of_synced_chapter_task_is_scheduled_like_a_new_card(self):
        headers = await self._login()
        me = await self.client.get("/api/auth/me", headers=headers)
        async with self.sessionmaker() as session:
            user_id = me.json()["id"]
            material = Material(user_id=user_id, title="复习资料", content="费曼复盘", content_status="extracted")
            session.add(material)
            await session.flush()
            chapter = Chapter(material_id=material.id, title="费曼复盘", order_index=1, mastery_level=40)
            session.add(chapter)
            await session.flush()
            goal = Goal(user_id=user_id, title="学习费曼")
            session.add(goal)
            await session.flush()
            task = Task(goal_id=goal.id, chapter_id=chapter.id, title="学这章")
            session.add(task)
            await session.commit()
            task_id = task.id

        # Merely GETting the review list must never schedule an unread chapter.
        self.assertEqual(await self._chapter_tasks(headers), [])
        self.assertEqual(await self._chapter_tasks(headers), [])

        learned = await self.client.put(
            f"/api/goals/tasks/{task_id}", json={"status": "completed"}, headers=headers
        )
        self.assertEqual(learned.status_code, 200, learned.text)
        [task] = await self._chapter_tasks(headers)
        self.assertEqual(task["interval_days"], 1)
        self.assertEqual(task["repetitions"], 0)
        # Tomorrow's review is shown in ALL, not in the due-only list.
        due = await self.client.get("/api/review/tasks", headers=headers)
        self.assertEqual(due.status_code, 200, due.text)
        self.assertEqual(due.json(), [])

        completed = await self.client.post(
            f"/api/review/tasks/{task['task_id']}/complete",
            json={"attempt_id": str(uuid.uuid4()), "quality": 4},
            headers=headers,
        )
        self.assertEqual(completed.status_code, 200, completed.text)

        [reviewed] = await self._chapter_tasks(headers)
        next_review = datetime.fromisoformat(reviewed["scheduled_date"])
        # A brand-new card answered "Good" comes back within days, not ~122 days later.
        self.assertGreater(next_review, datetime.now(timezone.utc))
        self.assertLessEqual(next_review, datetime.now(timezone.utc) + timedelta(days=3))
        self.assertEqual(reviewed["repetitions"], 1)


if __name__ == "__main__":
    unittest.main()
