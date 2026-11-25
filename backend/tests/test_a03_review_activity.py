"""A03: historical counts, local boundaries and wrong-notebook retries."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.main import app  # register all model metadata
from app.models.coach import CoachPreference
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter
from app.models.question import Question, WrongQuestion, ReviewSchedule
from app.models.user import User
from app.routers.wrong_questions import WrongQuestionReview, review_wrong_question
from app.services.coach_tools import execute_coach_read_tool
from app.services.learning_event_service import record_review_completed_event
from app.services.review_stats import review_activity, review_period_bounds
from app.services.weekly_learning_report_service import build_weekly_learning_report


class ReviewActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'a03.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            db.add_all([User(id=i, username=f"a03-{i}", email=f"a03-{i}@example.com",
                             hashed_password="hash", is_active=True) for i in (1, 2)])
            db.add(CoachPreference(user_id=1, time_zone="Asia/Shanghai"))
            await db.commit()

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def event(self, db, when, *, key=1, kind="anki_card", quality=4, user=1, due=None):
        return await record_review_completed_event(
            db, user, entity_type="review_schedule", entity_id=key,
            scheduled_for=due or when, source="test", item_type=kind,
            item_id=key, quality=quality, occurred_at=when,
        )

    async def test_attempts_items_quality_owner_and_half_open_local_day(self):
        start, end = datetime(2026, 10, 13, 16), datetime(2026, 10, 14, 16)
        async with self.sessions() as db:
            first = await self.event(db, start + timedelta(minutes=30))
            replay = await self.event(db, start + timedelta(minutes=30))
            self.assertEqual(first["id"], replay["id"])
            await self.event(db, start + timedelta(hours=1), quality=2)
            await self.event(db, start + timedelta(hours=2), key=2, kind="chapter", quality=3)
            await self.event(db, start + timedelta(hours=3), key=3, kind="question", quality=5)
            await self.event(db, start - timedelta(microseconds=1), key=4)
            await self.event(db, end, key=5)
            await self.event(db, start, key=6, user=2)
            # Mutable schedules deliberately disagree with historical evidence.
            db.add(ReviewSchedule(user_id=1, item_type="anki_card", item_id=1,
                                  status="pending", is_archived=True, completed_at=end))
            await db.commit()
            before = await db.scalar(select(func.count(LearningEvent.id)))
            result = await review_activity(db, 1, start_utc=start, end_utc=end)
            self.assertEqual(result, {"done": 4, "items": 3, "remembered": 3,
                                      "by_type": {"chapter": 1, "question": 1, "card": 2}})
            self.assertEqual(before, await db.scalar(select(func.count(LearningEvent.id))))
            self.assertEqual((await review_activity(db, 9, start_utc=start, end_utc=end))["done"], 0)

    async def test_coach_current_week_matches_report_and_details_are_events(self):
        now = datetime(2026, 10, 14, 16, 30)  # Shanghai Thursday 00:30
        async with self.sessions() as db:
            await self.event(db, datetime(2026, 10, 11, 15, 59), key=99)  # previous week
            for i in range(10):
                await self.event(db, now - timedelta(minutes=i), key=1, quality=3)
            await db.commit()
            bounds = await review_period_bounds(db, 1, days=7, now=now)
            self.assertEqual(bounds["start_utc"], datetime(2026, 10, 11, 16))
            day = await review_period_bounds(db, 1, days=1, now=now)
            self.assertEqual(day["start_utc"], datetime(2026, 10, 14, 16))
            report = await build_weekly_learning_report(db, 1, time_zone="Asia/Shanghai", now=now)
        with patch("app.database.async_session_maker", self.sessions), patch(
            "app.services.review_stats.utc_now_db", return_value=now
        ):
            coach = await execute_coach_read_tool(1, "get_study_stats", {"days": 7})
        self.assertEqual(coach["reviews_completed"], report["reviews"]["done"])
        self.assertEqual(coach["reviews_completed"], 10)
        self.assertEqual(coach["reviews_items"], 1)
        self.assertEqual(coach["reviews_by_type"], {"chapter": 0, "question": 0, "card": 10})
        self.assertEqual(report["consolidation"]["source_counts"]["reviews"], 8)
        self.assertTrue(report["consolidation"]["truncated"]["reviews"])
        self.assertTrue(all(s["source_ref"].startswith("review-event:")
                            for s in report["consolidation"]["sources"] if s["kind"] == "review"))

    async def test_wrong_notebook_emits_completed_and_next_schedule_once(self):
        now = datetime(2026, 10, 14, 16, 30)
        async with self.sessions() as db:
            material = Material(user_id=1, title="A03", content="")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="Chapter", order_index=1)
            db.add(chapter)
            await db.flush()
            question = Question(user_id=1, chapter_id=chapter.id, content="A question")
            db.add(question)
            await db.flush()
            wrong = WrongQuestion(user_id=1, question_id=question.id, mastery_status="weak")
            db.add(wrong)
            await db.commit()
            wrong_id = wrong.id
        body = WrongQuestionReview(attempt_id=uuid4(), quality=4)
        with patch("app.routers.wrong_questions.utc_now_db", return_value=now):
            for _ in range(2):
                async with self.sessions() as db:
                    await review_wrong_question(wrong_id, body, db, await db.get(User, 1))
                    await db.commit()
        async with self.sessions() as db:
            events = (await db.scalars(select(LearningEvent).where(
                LearningEvent.event_type.in_(["review.completed", "review.scheduled"])
            ))).all()
            self.assertEqual(sorted(e.event_type for e in events), ["review.completed", "review.scheduled"])
            completed = next(e for e in events if e.event_type == "review.completed")
            self.assertEqual(completed.event_data["item_type"], "question")
            self.assertEqual(completed.event_data["scheduled_for"], "2026-10-14T16:30:00Z")
            self.assertEqual((await db.get(WrongQuestion, wrong_id)).review_count, 1)
            self.assertEqual((await review_activity(
                db, 1, start_utc=now, end_utc=now + timedelta(seconds=1)))["done"], 1)
