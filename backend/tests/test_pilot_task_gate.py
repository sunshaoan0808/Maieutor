"""Pilot acceptance gate: all tasks in a solder goal require a passed evaluation."""
from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.services.user_today import user_today


class PilotTaskGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.temp.name) / 'pilot_gate.db'}"
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async def override():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        async with self.factory.begin() as db:
            user = User(username="gate_user", email="gate@example.com", hashed_password="hash")
            db.add(user)
            await db.flush()
            self.user_id = int(user.id)
            today = await user_today(db, self.user_id)
            material = Material(user_id=self.user_id, title="焊点可靠性", content="# 焊点")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="第1讲")
            db.add(chapter)
            await db.flush()
            pilot_goal = Goal(
                user_id=self.user_id, title="焊点可靠性寿命预测模型精读", material_id=material.id
            )
            normal_goal = Goal(user_id=self.user_id, title="Python 入门", material_id=material.id)
            db.add_all([pilot_goal, normal_goal])
            await db.flush()
            self.chapter_id = int(chapter.id)
            self.pilot_goal_id = int(pilot_goal.id)
            self.pilot_task = Task(
                goal_id=pilot_goal.id, chapter_id=chapter.id, title="试点任务",
                planned_date=today, status="pending", task_type="learn",
            )
            self.normal_task = Task(
                goal_id=normal_goal.id, title="普通任务",
                planned_date=today, status="pending", task_type="learn",
            )
            db.add_all([self.pilot_task, self.normal_task])
            await db.flush()
            self.pilot_task_id = int(self.pilot_task.id)
            self.normal_task_id = int(self.normal_task.id)
        self.headers = {
            "Authorization": "Bearer " + create_access_token({
                "sub": str(self.user_id), "token_version": 0,
            })
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def add_evaluation(self, task_id: int, *, passed: bool):
        async with self.factory.begin() as db:
            db.add(OutputEvaluation(
                user_id=self.user_id, attempt_id=str(uuid.uuid4()), task_id=task_id,
                output_text="answer", rubric="rubric", grounding="chapter_text",
                score=85 if passed else 60, verdict="通过" if passed else "需改进",
                passed=passed,
            ))

    async def test_pilot_task_payload_and_server_side_gate(self):
        response = await self.client.get(
            f"/api/goals/tasks/{self.pilot_task_id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["pilot_gate"])

        blocked = await self.client.put(
            f"/api/goals/tasks/{self.pilot_task_id}",
            json={"status": "completed"}, headers=self.headers,
        )
        self.assertEqual(blocked.status_code, 409)
        self.assertIn("验收", blocked.json()["detail"])

        await self.add_evaluation(self.pilot_task_id, passed=False)
        still_blocked = await self.client.put(
            f"/api/goals/tasks/{self.pilot_task_id}",
            json={"status": "completed"}, headers=self.headers,
        )
        self.assertEqual(still_blocked.status_code, 409)

        await self.add_evaluation(self.pilot_task_id, passed=True)
        allowed = await self.client.put(
            f"/api/goals/tasks/{self.pilot_task_id}",
            json={"status": "completed"}, headers=self.headers,
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["status"], "completed")
        self.assertTrue(allowed.json()["pilot_gate"])

    async def test_non_pilot_task_keeps_old_behavior(self):
        response = await self.client.get(
            f"/api/goals/tasks/{self.normal_task_id}", headers=self.headers
        )
        self.assertFalse(response.json()["pilot_gate"])
        done = await self.client.put(
            f"/api/goals/tasks/{self.normal_task_id}",
            json={"status": "completed"}, headers=self.headers,
        )
        self.assertEqual(done.status_code, 200)
        self.assertEqual(done.json()["status"], "completed")

    async def test_lesson_finish_does_not_bypass_pilot_gate(self):
        url = f"/api/lessons/chapters/{self.chapter_id}/complete"
        # Both courses share this material. An ambiguous legacy submit must not settle either.
        ambiguous = await self.client.post(url, headers=self.headers)
        self.assertEqual(ambiguous.status_code, 409)
        response = await self.client.post(
            url, params={"goal_id": self.pilot_goal_id}, headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.pilot_task_id, response.json()["completed_task_ids"])
        async with self.factory() as db:
            task = await db.get(Task, self.pilot_task_id)
            self.assertEqual(task.status, "pending")
