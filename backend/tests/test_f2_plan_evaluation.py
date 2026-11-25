"""F2: a linked plan checkbox cannot silently bypass a learning evaluation."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from datetime import date

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.main import app
from app.models.goal import Goal, Task
from app.models.user import User
from app.services.plan_integrity_service import save_plan


class PlanEvaluationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'f2.sqlite'}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            db.add(User(id=1, username="f2", email="f2@example.com", hashed_password="test"))
            db.add(Goal(id=1, user_id=1, title="Learning"))
            await db.flush()
            db.add(Task(id=1, goal_id=1, title="Learning task", task_type="learn", status="pending"))

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_learning_checkbox_requires_explicit_evaluation_or_skip(self):
        async with self.sessions.begin() as db:
            task, user = await db.get(Task, 1), await db.get(User, 1)
            for kind in ("learn", "practice", "summarize", None):
                task.task_type = kind
                await db.flush()
                with self.assertRaises(HTTPException) as caught:
                    await save_plan(db, user, "2026-10-15", f"- [x] Task <!-- task:1:v{task.sync_version} -->", 0)
                self.assertEqual(caught.exception.status_code, 422)
                self.assertEqual(caught.exception.detail["code"], "TASK_EVALUATION_REQUIRED")
                self.assertEqual(task.status, "pending")

    async def test_review_task_checkbox_keeps_direct_completion(self):
        async with self.sessions.begin() as db:
            task, user = await db.get(Task, 1), await db.get(User, 1)
            task.task_type = "review"
            await db.flush()
            with patch("app.services.understanding_runtime.enqueue_understanding", new=AsyncMock()):
                await save_plan(db, user, "2026-10-15", f"- [x] Review <!-- task:1:v{task.sync_version} -->", 0)
            self.assertEqual(task.status, "completed")

    async def test_plain_markdown_notes_still_save_without_becoming_tasks(self):
        async with self.sessions.begin() as db:
            with patch("app.services.understanding_runtime.enqueue_understanding", new=AsyncMock()):
                row = await save_plan(db, await db.get(User, 1), "2026-10-15", "- [x] Personal note", 0)
            self.assertEqual(row.content, "- [x] Personal note")
            self.assertEqual((await db.get(Task, 1)).status, "pending")
