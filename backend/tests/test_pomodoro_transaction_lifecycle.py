"""Real yield-dependency/background ordering on independent file-SQLite connections."""
import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import app.models
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.coach import CoachActionAttempt, CoachNudge, CoachSkillStats
from app.models.learning_event import LearningEvent
from app.models.pomodoro import Pomodoro
from app.models.user import User
from app.models.user_profile import UserProfile
from app.routers.pomodoro import router
from app.services.coach_action_attempt_service import bind_coach_attempt_to_domain_event
from app.services.profile_service import compute_and_save_profile
from app.utils.utc import utc_now_db


class PomodoroTransactionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.temp.name) / 'lifecycle.db'}",
            poolclass=NullPool, connect_args={"timeout": 0.2},
        )

        @event.listens_for(self.engine.sync_engine, "connect")
        def configure(connection, _record):
            cursor = connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=200")
            cursor.close()

        self.fail_commit = False
        owner = self

        class TestSession(AsyncSession):
            async def commit(self):
                if owner.fail_commit:
                    owner.fail_commit = False
                    raise RuntimeError("controlled commit failure")
                await super().commit()

        self.sessions = async_sessionmaker(self.engine, class_=TestSession, expire_on_commit=False)
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.sessions() as session:
            user = User(username="lifecycle", email="lifecycle@example.test", hashed_password="hash")
            session.add(user)
            await session.flush()
            self.uid = int(user.id)
            await session.commit()

        # Keep the real get_db yield/commit/rollback code and BackgroundTasks.
        # Authentication still reads through a request-scoped get_db dependency.
        async def actor(db: AsyncSession = Depends(get_db)):
            return await db.get(User, self.uid)

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/pomodoro")
        self.app.dependency_overrides[get_current_user] = actor
        self.factory_patch = patch("app.database.async_session_maker", self.sessions)
        self.factory_patch.start()
        self.client = AsyncClient(transport=ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://test")
        self.observed = []
        self.background_started = asyncio.Event()
        self.background_release = asyncio.Event()
        self.background_release.set()

        async def observe_then_refresh(session, user_id):
            rows = list((await session.scalars(select(Pomodoro).where(Pomodoro.user_id == user_id))).all())
            attempts = list((await session.scalars(select(CoachActionAttempt))).all())
            count = await session.scalar(select(func.count(LearningEvent.id)).where(
                LearningEvent.event_type == "pomodoro.completed"))
            self.observed.append({"completed": [row.completed for row in rows],
                                  "attempts": [row.status for row in attempts], "events": count})
            self.background_started.set()
            await self.background_release.wait()
            return await compute_and_save_profile(session, user_id)

        self.profile_patch = patch("app.services.profile_service.compute_and_save_profile", side_effect=observe_then_refresh)
        self.profile_spy = self.profile_patch.start()

    async def asyncTearDown(self):
        self.background_release.set()
        await self.client.aclose()
        self.profile_patch.stop()
        self.factory_patch.stop()
        await self.engine.dispose()
        self.temp.cleanup()

    async def seed(self, *, coach=False):
        now = utc_now_db()
        async with self.sessions() as session:
            if coach:
                session.add(CoachNudge(id="nudge", user_id=self.uid, skill_id="restart_after_interruption",
                    channel="in_app", priority="normal", title="Focus", body="Try focus",
                    suggested_action={"type": "start_focus"}, route="/pomodoro", status="pending"))
                await session.flush()
                session.add(CoachActionAttempt(id="attempt", user_id=self.uid, nudge_id="nudge",
                    action_type="start_focus", route="/pomodoro", status="started"))
                await session.flush()
            row = Pomodoro(user_id=self.uid, task_name="Focus", duration=25, planned_duration=25,
                started_at=now-timedelta(minutes=25), time_basis="utc", completed=False,
                coach_action_attempt_id="attempt" if coach else None)
            session.add(row)
            await session.commit()
            return int(row.id)

    async def test_background_sees_committed_completion_and_immediate_retry_is_idempotent(self):
        pid = await self.seed(coach=True)
        self.background_release.clear()
        payload = {"completed": True, "actual_duration": 25}
        first = asyncio.create_task(self.client.put(f"/api/pomodoro/{pid}/complete", json=payload))
        try:
            await asyncio.wait_for(self.background_started.wait(), timeout=5)
            retry = await asyncio.wait_for(self.client.put(f"/api/pomodoro/{pid}/complete", json=payload), timeout=3)
            self.assertEqual(retry.status_code, 200, retry.text)
        finally:
            self.background_release.set()
            response = await asyncio.wait_for(first, timeout=5)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.observed, [{"completed": [True], "attempts": ["completed"], "events": 1}])
        self.assertEqual(self.profile_spy.await_count, 1)
        async with self.sessions() as session:
            self.assertIsNotNone(await session.get(UserProfile, self.uid))
            stats = await session.scalar(select(CoachSkillStats).where(CoachSkillStats.user_id == self.uid))
            self.assertEqual(stats.completed_count, 1)

    async def test_batch_commits_all_records_before_one_refresh_and_retry(self):
        payload = {"records": [{"client_record_id": "offline-a", "task_name": "A", "duration": 10},
                               {"client_record_id": "offline-b", "task_name": "B", "duration": 15}],
                   "completed_ats": ["2026-10-07T10:00:00Z", "2026-10-07T11:00:00Z"]}
        first = await self.client.post("/api/pomodoro/batch", json=payload)
        self.assertEqual(first.status_code, 200, first.text)
        retry = await self.client.post("/api/pomodoro/batch", json=payload)
        self.assertEqual(retry.status_code, 200, retry.text)
        self.assertEqual(first.json()["created"], 2)
        self.assertEqual(retry.json()["created"], 0)
        self.assertEqual(retry.json()["ids"], first.json()["ids"])
        self.assertEqual(self.observed, [{"completed": [True, True], "attempts": [], "events": 2}])
        async with self.sessions() as session:
            self.assertIsNotNone(await session.get(UserProfile, self.uid))
            self.assertEqual(await session.scalar(select(func.count(Pomodoro.id))), 2)
            self.assertEqual(await session.scalar(select(func.count(LearningEvent.id)).where(
                LearningEvent.event_type == "pomodoro.completed")), 2)

    async def test_failure_after_feedback_rolls_back_domain_event_and_feedback(self):
        pid = await self.seed(coach=True)

        async def fail_after_binding(*args, **kwargs):
            await bind_coach_attempt_to_domain_event(*args, **kwargs)
            raise ValueError("controlled feedback failure")

        with patch("app.routers.pomodoro.bind_coach_attempt_to_domain_event", side_effect=fail_after_binding):
            response = await self.client.put(f"/api/pomodoro/{pid}/complete", json={"completed": True, "actual_duration": 25})
        self.assertEqual(response.status_code, 400, response.text)
        async with self.sessions() as session:
            row = await session.get(Pomodoro, pid)
            self.assertFalse(row.completed)
            self.assertIsNone(row.ended_at)
            self.assertEqual((await session.get(CoachActionAttempt, "attempt")).status, "started")
            self.assertEqual((await session.get(CoachNudge, "nudge")).status, "pending")
            self.assertEqual(await session.scalar(select(func.count(LearningEvent.id))), 0)
            self.assertEqual(await session.scalar(select(func.count(CoachSkillStats.id))), 0)
        self.assertEqual(self.profile_spy.await_count, 0)

    async def test_commit_failure_returns_error_without_running_background(self):
        pid = await self.seed()
        self.fail_commit = True
        response = await self.client.put(f"/api/pomodoro/{pid}/complete", json={"completed": True, "actual_duration": 25})
        self.assertEqual(response.status_code, 500, response.text)
        async with self.sessions() as session:
            row = await session.get(Pomodoro, pid)
            self.assertFalse(row.completed)
            self.assertIsNone(row.ended_at)
            self.assertEqual(await session.scalar(select(func.count(LearningEvent.id))), 0)
            self.assertIsNone(await session.get(UserProfile, self.uid))
        self.assertEqual(self.profile_spy.await_count, 0)
