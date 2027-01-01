"""P02 validates bounded reads without timing-sensitive assertions."""
import tempfile
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import delete, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.database import Base
from app.models.coach import CoachPreference
from app.models.goal import Goal, Task
from app.models.material import Material
from app.models.progress import MaterialProfile
from app.models.material import Chapter, Material
from app.models.question import ReviewSchedule
from app.models.user import User
from app.routers.learning import get_learning_dashboard, get_progress_engine
from scripts.measure_p02_p03 import seed


class AggregateReadBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'p02.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_dashboard_local_day_counts_and_recommendation_rows_are_bounded(self):
        now = datetime(2026, 10, 15, 16, 30)
        start, end = datetime(2026, 10, 15, 16), datetime(2026, 10, 16, 16)
        today = datetime(2026, 10, 16).date()
        async with self.sessions() as db:
            db.add_all([User(id=i, username=f"p02-{i}", email=f"p02-{i}@example.invalid",
                             hashed_password="hash") for i in (1, 2)])
            db.add_all([Goal(id=i, user_id=i, title=f"Goal {i}") for i in (1, 2)])
            db.add(CoachPreference(user_id=1, time_zone="Asia/Shanghai"))
            db.add_all([
                Task(id=1, goal_id=1, title="today", planned_date=today, status="pending"),
                Task(id=2, goal_id=1, title="completed older plan", planned_date=today-timedelta(days=1),
                     status="completed", completed_at=start),
                Task(id=3, goal_id=1, title="next boundary", planned_date=today,
                     status="completed", completed_at=end),
                Task(id=4, goal_id=2, title="foreign", planned_date=today,
                     status="completed", completed_at=start),
            ])
            db.add_all([Task(goal_id=1, title=f"old {i}", planned_date=today-timedelta(days=30),
                             status="pending") for i in range(1000)])
            db.add(Material(id=1, user_id=1, title="Book", content="Text"))
            db.add_all([Chapter(id=i+1, material_id=1, title=f"Chapter {i+1}", content="Text")
                        for i in range(100)])
            db.add_all([ReviewSchedule(user_id=1, item_type="chapter", item_id=i+1,
                                      scheduled_date=start-timedelta(days=1), status="pending",
                                      is_archived=False) for i in range(100)])
            await db.commit()
        loaded = Counter()
        def observe(_session, row):
            loaded[type(row).__name__] += 1
        event.listen(AsyncSession.sync_session_class, "loaded_as_persistent", observe)
        try:
            async with self.sessions() as db:
                user = await db.get(User, 1)
                with patch("app.routers.learning.utc_now_db", return_value=now):
                    result = await get_learning_dashboard(db, user)
        finally:
            event.remove(AsyncSession.sync_session_class, "loaded_as_persistent", observe)
        self.assertEqual(result["today"], "2026-10-16")
        self.assertEqual(result["today_task_count"], 2)
        self.assertEqual(result["today_pending_count"], 1)
        self.assertEqual(result["today_completed_count"], 1)
        self.assertEqual(result["due_review_count"], 100)
        self.assertEqual(loaded["Task"], 2)
        self.assertEqual(loaded["ReviewSchedule"], 3)
        self.assertEqual(len([a for a in result["recommended_actions"] if a["type"] == "review"]), 3)

    async def test_progress_does_not_read_full_bodies_and_retains_unprofiled_classification(self):
        await seed(self.engine, 10, 10)
        async with self.sessions() as db:
            await db.execute(delete(MaterialProfile).where(MaterialProfile.material_id == 1))
            material = await db.get(Material, 1)
            material.title = "教材 课本 Chapter 章节"
            await db.commit()
        statements = []
        def sql(_conn, _cursor, statement, _parameters, _context, _many):
            statements.append(statement)
        event.listen(self.engine.sync_engine, "before_cursor_execute", sql)
        try:
            async with self.sessions() as db:
                result = await get_progress_engine(False, .4, .25, .2, .15, db, await db.get(User, 1))
        finally:
            event.remove(self.engine.sync_engine, "before_cursor_execute", sql)
        self.assertEqual(result["material_count"], 10)
        first = next(row for row in result["materials"] if row["material_id"] == 1)
        self.assertTrue(first["is_textbook"])
        self.assertEqual(first["profile_source"], None)
        self.assertEqual(first["practice_correct_rate"], 75.0)
        self.assertEqual(first["output_quality"], 70.0)
        self.assertEqual(first["mastery_reason"], "evidence_insufficient")
        queries = "\n".join(statements)
        self.assertIn("substr(materials.content", queries)
        self.assertNotIn("chapters.content", queries)
        self.assertNotIn("questions.content", queries)
        self.assertNotIn("output_evaluations.output_text", queries)
