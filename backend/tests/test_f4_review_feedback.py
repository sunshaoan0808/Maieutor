"""F4 returns saved scheduler feedback and retains the learner's optional recall."""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.main import app
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter
from app.models.question import Question, WrongQuestion, ReviewSchedule
from app.models.user import User
from app.routers.review import ReviewCompleteRequest, complete_review_task
from app.routers.wrong_questions import WrongQuestionReview, review_wrong_question
from app.utils.utc import to_utc_iso


class ReviewFeedbackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'f4.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            db.add(User(id=1, username="f4", email="f4@example.com", hashed_password="hash"))
            material = Material(user_id=1, title="F4")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="F4 Chapter", order_index=1)
            db.add(chapter)
            await db.flush()
            question = Question(user_id=1, chapter_id=chapter.id, content="Recall")
            db.add(question)
            await db.flush()
            wrong = WrongQuestion(user_id=1, question_id=question.id, mastery_status="not_mastered")
            db.add(wrong)
            await db.flush()
            task = ReviewSchedule(user_id=1, item_type="question", item_id=wrong.id,
                                  status="pending", scheduled_date=datetime(2026, 10, 14))
            db.add(task)
            await db.commit()
            self.task_id, self.wrong_id = task.id, wrong.id

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_optional_answers_are_bounded(self):
        for schema in (ReviewCompleteRequest, WrongQuestionReview):
            body = schema(attempt_id=uuid4(), quality=3, user_answer="答" * 500)
            self.assertEqual(len(body.user_answer), 500)
            with self.assertRaises(ValidationError):
                schema(attempt_id=uuid4(), quality=3, user_answer="答" * 501)
            self.assertIsNone(schema(attempt_id=uuid4(), quality=3).user_answer)

    async def test_review_center_returns_true_transition_and_replays_same_feedback(self):
        body = ReviewCompleteRequest(attempt_id=uuid4(), quality=4, user_answer="My recalled answer")
        responses = []
        for _ in range(2):
            async with self.sessions() as db:
                response = await complete_review_task(self.task_id, body, db, await db.get(User, 1))
                responses.append(response if isinstance(response, dict) else json.loads(response.body))
                await db.commit()
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(responses[0]["mastery_status_before"], "not_mastered")
        self.assertEqual(responses[0]["mastery_status_after"], "mastered")
        async with self.sessions() as db:
            task = await db.get(ReviewSchedule, self.task_id)
            self.assertEqual(responses[0]["next_review_at"], to_utc_iso(task.scheduled_date))
            events = (await db.scalars(select(LearningEvent).where(
                LearningEvent.event_type == "review.completed"))).all()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_data["user_answer"], body.user_answer)

    async def test_notebook_returns_same_transition_contract(self):
        body = WrongQuestionReview(attempt_id=uuid4(), quality=2, user_answer="Partial recall")
        async with self.sessions() as db:
            response = await review_wrong_question(self.wrong_id, body, db, await db.get(User, 1))
            await db.commit()
            wrong = await db.get(WrongQuestion, self.wrong_id)
            self.assertEqual(response["mastery_status_before"], "not_mastered")
            self.assertEqual(response["mastery_status_after"], "partial")
            self.assertEqual(response["next_review_at"], to_utc_iso(wrong.next_review_at))
            event = await db.scalar(select(LearningEvent).where(
                LearningEvent.event_type == "review.completed"))
            self.assertEqual(event.event_data["user_answer"], body.user_answer)
