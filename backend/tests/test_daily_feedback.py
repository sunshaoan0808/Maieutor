"""F2/F7/F10/F11: isolated SQLite, fixed local clocks and competing devices."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.main import app  # register models; no application lifespan/production connection
from app.models.coach import CoachPreference
from app.models.daily_feedback import DayCompletionAck
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.notification import UserNotification
from app.models.pomodoro import Pomodoro
from app.models.progress import OutputEvaluation
from app.models.question import ReviewSchedule
from app.models.user import User
from app.services.daily_feedback import claim_day_completion
from app.services.day_progress import get_day_progress
from app.services.learning_event_service import record_review_completed_event
from app.services.plan_integrity_service import save_plan
from app.services.review_reminders import maybe_send_review_reminder, run_review_reminder_cycle, snooze_review_reminder
from app.services.task_completion import complete_task

NOW = datetime(2026, 10, 15, 12, 5)  # Shanghai 20:05
DAY = date(2026, 10, 15)


class DailyFeedbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'feedback.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            db.add_all([User(id=i, username=f"feedback-{i}", email=f"feedback-{i}@example.com",
                             hashed_password="test", is_active=True, locale="en-US") for i in (1, 2, 3)])
            db.add(CoachPreference(user_id=1, time_zone="Asia/Shanghai", proactive_enabled=False))
            db.add(CoachPreference(user_id=2, time_zone="Asia/Shanghai", review_reminder_enabled=False))
            db.add(Goal(id=1, user_id=1, title="Vectors"))
            await db.flush()
            db.add_all([Task(id=i, goal_id=1, title=f"Task {i}", task_type="learn",
                             planned_date=DAY, status="pending") for i in (1, 2)])
            for i in range(1, 3):
                db.add(ReviewSchedule(user_id=1, item_type="chapter", item_id=i, status="pending",
                                      is_archived=False, scheduled_date=NOW - timedelta(days=1)))

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def complete(self, task_id):
        async with self.sessions.begin() as db:
            return await complete_task(db, 1, await db.get(Task, task_id), source="test", completed_at=NOW)

    async def test_daily_progress_utc_half_open_real_sources_and_read_only(self):
        start = datetime(2026, 10, 14, 16)
        end = datetime(2026, 10, 15, 16)
        async with self.sessions.begin() as db:
            for i, when in enumerate([start - timedelta(microseconds=1), start, end], 1):
                db.add(OutputEvaluation(user_id=1, task_id=1, score=70 + i, created_at=when))
            db.add(OutputEvaluation(user_id=2, task_id=1, score=100, created_at=start))
            db.add(Pomodoro(user_id=1, started_at=start, ended_at=start + timedelta(minutes=25),
                            time_basis="utc", record_origin="recorded", completed=True,
                            duration=25, planned_duration=25, actual_duration=25))
            await record_review_completed_event(db, 1, entity_type="review_schedule", entity_id=1,
                scheduled_for=start, source="test", item_type="chapter", item_id=1,
                quality=3, occurred_at=start)
        statements = []
        def collect(_conn, _cursor, statement, _params, _context, _many):
            statements.append(statement.strip().upper())
        event.listen(self.engine.sync_engine, "before_cursor_execute", collect)
        try:
            async with self.sessions() as db:
                result = await get_day_progress(db, 1, now=NOW)
                yesterday = await get_day_progress(db, 1, now=NOW, day="yesterday")
            self.assertEqual(result["day"], "2026-10-15")
            self.assertEqual(result["focus_minutes"], 25)
            self.assertEqual(result["pomodoros"], 1)
            self.assertEqual(result["reviews"]["remembered"], 1)
            self.assertEqual([e["score"] for e in result["evaluations"]], [72])
            self.assertEqual([e["score"] for e in yesterday["evaluations"]], [71])
            self.assertEqual(result["mastery_changes"], [])
            self.assertEqual(result["tasks_total"], 2)
            self.assertFalse(result["completion_ready"])
            self.assertFalse(any(s.startswith(("INSERT", "UPDATE", "DELETE")) for s in statements))
        finally:
            event.remove(self.engine.sync_engine, "before_cursor_execute", collect)

    async def test_yesterday_uses_dst_calendar_boundaries(self):
        async with self.sessions.begin() as db:
            preference = await db.get(CoachPreference, 1)
            preference.time_zone = "America/New_York"
            # March 8 has 23 hours; local March 9 00:30 cannot subtract 24h.
            for score, when in [(10, datetime(2026, 3, 8, 4, 59)),
                                (20, datetime(2026, 3, 8, 5)),
                                (30, datetime(2026, 3, 9, 4))]:
                db.add(OutputEvaluation(user_id=1, task_id=1, score=score, created_at=when))
        async with self.sessions() as db:
            result = await get_day_progress(db, 1, day="yesterday", now=datetime(2026, 3, 9, 4, 30))
            self.assertEqual(result["day"], "2026-03-08")
            self.assertEqual([item["score"] for item in result["evaluations"]], [20])

    async def test_completion_transition_fact_and_competing_device_claims(self):
        first = await self.complete(1)
        self.assertFalse(first.day_all_done_now)
        last = await self.complete(2)
        self.assertTrue(last.day_all_done_now)
        async def claim():
            async with self.sessions.begin() as db:
                return await claim_day_completion(db, 1, expected_day=DAY, now=NOW)
        results = await asyncio.gather(claim(), claim())
        self.assertEqual(sum(result["claimed"] for result in results), 1)
        claimed = next(result for result in results if result["claimed"])
        self.assertEqual(claimed["progress"]["due_reviews"], 2)
        async with self.sessions.begin() as db:
            task = await db.get(Task, 2)
            task.status = "pending"
            await db.flush()
            self.assertFalse((await claim_day_completion(db, 1, now=NOW))["claimed"])
            await complete_task(db, 1, task, source="test", completed_at=NOW + timedelta(minutes=1))
        self.assertFalse((await claim())["claimed"])
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count(DayCompletionAck.id))), 1)
            self.assertEqual(await db.scalar(select(func.count(LearningEvent.id)).where(
                LearningEvent.event_type == "day.tasks_all_completed")), 1)

    async def test_claim_requires_real_event_local_day_and_own_nonempty_tasks(self):
        async with self.sessions.begin() as db:
            for task in (await db.scalars(select(Task))).all():
                task.status = "completed"
            await db.flush()
            self.assertFalse((await claim_day_completion(db, 1, now=NOW))["claimed"])
            self.assertFalse((await claim_day_completion(db, 2, now=NOW))["claimed"])
        await self.complete(1)  # no transition -> cannot manufacture the missing fact
        async with self.sessions() as db:
            self.assertFalse((await claim_day_completion(db, 1, now=NOW, expected_day=DAY - timedelta(days=1)))["claimed"])

    async def test_concurrent_last_tasks_emit_one_completion_fact(self):
        async def complete_one(task_id):
            async with self.sessions.begin() as db:
                task = await db.get(Task, task_id)
                return await complete_task(db, 1, task, source="device", completed_at=NOW)
        results = await asyncio.gather(complete_one(1), complete_one(2))
        self.assertEqual(sum(result.day_all_done_now for result in results), 1)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(select(func.count(LearningEvent.id)).where(
                LearningEvent.event_type == "day.tasks_all_completed")), 1)

    async def test_non_today_task_cannot_emit_today_completion(self):
        await self.complete(1)
        await self.complete(2)
        async with self.sessions.begin() as db:
            db.add(Task(id=3, goal_id=1, title="Tomorrow", task_type="learn", planned_date=DAY + timedelta(days=1)))
        self.assertFalse((await self.complete(3)).day_all_done_now)

    async def test_reminder_independent_of_proactive_and_deduplicated_english(self):
        self.assertEqual(await run_review_reminder_cycle(self.sessions, now=NOW), 1)
        self.assertEqual(await run_review_reminder_cycle(self.sessions, now=NOW), 0)
        async with self.sessions() as db:
            notification = await db.scalar(select(UserNotification))
            self.assertEqual(notification.title, "2 reviews left today")
            self.assertEqual(notification.kind, "review")
            self.assertEqual(notification.priority, "normal")
            self.assertEqual(notification.dedupe_key, "review_reminder:2026-10-15")

    async def test_reminder_quiet_disabled_and_window_end(self):
        async with self.sessions.begin() as db:
            user, pref = await db.get(User, 1), await db.get(CoachPreference, 1)
            pref.quiet_hours_start, pref.quiet_hours_end = "19:00", "08:00"
            self.assertFalse(await maybe_send_review_reminder(db, user, pref, now=NOW))
            pref.quiet_hours_start = pref.quiet_hours_end = None
            self.assertFalse(await maybe_send_review_reminder(db, user, pref, now=NOW.replace(hour=13, minute=0)))
            pref.review_reminder_enabled = False
            self.assertFalse(await maybe_send_review_reminder(db, user, pref, now=NOW))

    async def test_review_done_today_only_reminds_with_at_least_three_left(self):
        async with self.sessions.begin() as db:
            await record_review_completed_event(db, 1, entity_type="review_schedule", entity_id=9,
                scheduled_for=NOW, source="test", item_type="chapter", item_id=9, quality=4, occurred_at=NOW)
            user, pref = await db.get(User, 1), await db.get(CoachPreference, 1)
            self.assertFalse(await maybe_send_review_reminder(db, user, pref, now=NOW))
            db.add(ReviewSchedule(user_id=1, item_type="chapter", item_id=3, status="pending",
                                  is_archived=False, scheduled_date=NOW))
            await db.flush()
            self.assertTrue(await maybe_send_review_reminder(db, user, pref, now=NOW))

    async def test_snooze_persistent_override_quiet_and_next_day_suppression(self):
        async with self.sessions.begin() as db:
            result = await snooze_review_reminder(db, 1, now=NOW)
            self.assertTrue(result["scheduled"])
        self.assertEqual(await run_review_reminder_cycle(self.sessions, now=NOW), 0)
        self.assertEqual(await run_review_reminder_cycle(self.sessions, now=NOW + timedelta(hours=2)), 1)
        async with self.sessions.begin() as db:
            pref = await db.get(CoachPreference, 1)
            pref.quiet_hours_start, pref.quiet_hours_end = "22:00", "08:00"
            self.assertFalse((await snooze_review_reminder(db, 1, now=NOW))["scheduled"])
            pref.quiet_hours_start = pref.quiet_hours_end = None
            result = await snooze_review_reminder(db, 1, now=NOW.replace(hour=15))  # local 23:05 -> tomorrow
            self.assertFalse(result["scheduled"])
            self.assertIsNone(pref.review_snoozed_until_utc)
            self.assertEqual(pref.review_snoozed_local_day, DAY)

    async def test_yesterday_dialog_cannot_snooze_into_a_new_local_day(self):
        async with self.sessions.begin() as db:
            result = await snooze_review_reminder(db, 1, expected_day=DAY,
                                                  now=datetime(2026, 10, 15, 16, 1))
            self.assertFalse(result["scheduled"])
            self.assertEqual(result["reason"], "day_changed")
            preference = await db.get(CoachPreference, 1)
            self.assertIsNone(preference.review_snoozed_local_day)
            self.assertIsNone(preference.review_snoozed_until_utc)

    async def test_missing_preferences_default_enabled(self):
        async with self.sessions.begin() as db:
            db.add(ReviewSchedule(user_id=3, item_type="chapter", item_id=10, status="pending",
                                  is_archived=False, scheduled_date=NOW))
        # No preference row defaults to UTC, and does not require proactive_enabled.
        self.assertEqual(await run_review_reminder_cycle(self.sessions, now=NOW.replace(hour=20)), 1)

    async def test_markdown_cannot_bypass_learning_evaluation_but_review_can_complete(self):
        async with self.sessions.begin() as db:
            user, task = await db.get(User, 1), await db.get(Task, 1)
            with self.assertRaises(HTTPException) as caught:
                await save_plan(db, user, DAY.isoformat(), f"- [x] Task <!-- task:1:v{task.sync_version} -->", 0)
            self.assertEqual(caught.exception.status_code, 422)
            self.assertEqual(task.status, "pending")
            task.task_type = "review"
            await db.flush()
            with patch("app.services.understanding_runtime.enqueue_understanding", return_value=None):
                await save_plan(db, user, DAY.isoformat(), f"- [x] Task <!-- task:1:v{task.sync_version} -->", 0)
            self.assertEqual(task.status, "completed")
            self.assertEqual(await db.scalar(select(func.count(LearningEvent.id)).where(
                LearningEvent.event_type == "review.completed")), 0)
