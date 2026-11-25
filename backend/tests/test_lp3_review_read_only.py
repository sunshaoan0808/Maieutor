"""LP3: review GET reads are side-effect-free and due counts agree everywhere."""
from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter
from app.models.question import Question, WrongQuestion, ReviewSchedule
from app.models.user import User
from app.services.agent_service import _collect_review_state
from app.services.review_due_count import count_due_reviews
from app.utils.utc import utc_now_db


class ReadOnlyReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name)/'lp3.sqlite'}")
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def override_db():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test")
        async with self.factory.begin() as db:
            a = User(username='read_only_A', email='read-only-a@example.com', hashed_password='hash')
            b = User(username='read_only_B', email='read-only-b@example.com', hashed_password='hash')
            db.add_all([a, b])
            await db.flush()
            self.aid, self.bid = a.id, b.id
            ma = Material(user_id=a.id, title='Unstudied', content='# intro')
            mb = Material(user_id=b.id, title='Someone else', content='# secret')
            db.add_all([ma, mb])
            await db.flush()
            chap_a = Chapter(material_id=ma.id, title='Not learned')
            chap_b = Chapter(material_id=mb.id, title='Other chapter')
            db.add_all([chap_a, chap_b])
            await db.flush()
            question = Question(user_id=a.id, chapter_id=chap_a.id, content='A question', answer='A')
            db.add(question)
            await db.flush()
            db.add(WrongQuestion(user_id=a.id, question_id=question.id,
                                 wrong_count=1, next_review_at=utc_now_db()))
        self.headers = {"Authorization": "Bearer " + create_access_token({
            "sub": str(self.aid), "token_version": 0
        })}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.tmp.cleanup()

    async def counts(self):
        async with self.factory() as db:
            out = {}
            for name, table in Base.metadata.tables.items():
                out[name] = int(await db.scalar(
                    select(func.count()).select_from(table)
                ) or 0)
            return out

    async def test_reading_review_lists_badge_dashboard_does_not_write_any_table(self):
        before = await self.counts()
        for url in ['/api/review/tasks', '/api/review/tasks?scope=all',
                    '/api/review/due-count', '/api/learning/dashboard']:
            response = await self.client.get(url, headers=self.headers)
            self.assertEqual(response.status_code, 200, (url, response.text[:300]))
        self.assertEqual(await self.counts(), before)
        # A fake user-created wrong question in this fixture needs a ONE-TIME
        # Alembic backfill; it must not be created by GET in production.
        self.assertEqual(before['review_schedule'], 0)

    async def test_badge_dashboard_coach_and_due_list_use_one_count(self):
        now = utc_now_db()
        async with self.factory.begin() as db:
            db.add_all([
                ReviewSchedule(user_id=self.aid, item_type='question',
                    item_id=1, scheduled_date=now - timedelta(days=2), interval_days=1,
                    ease_factor=250, repetitions=0, status='pending'),
                ReviewSchedule(user_id=self.aid, item_type='chapter',
                    item_id=1, scheduled_date=now - timedelta(days=1), interval_days=1,
                    ease_factor=250, repetitions=0, status='pending', is_archived=True),
                ReviewSchedule(user_id=self.bid, item_type='chapter',
                    item_id=2, scheduled_date=now - timedelta(days=1), interval_days=1,
                    ease_factor=250, repetitions=0, status='pending'),
            ])
        async with self.factory() as db:
            self.assertEqual(await count_due_reviews(db, self.aid, now), 1)
            coach = await _collect_review_state(db, self.aid, now)
            self.assertEqual(coach['due_review_count'], 1)
        badge = await self.client.get('/api/review/due-count', headers=self.headers)
        dashboard = await self.client.get('/api/learning/dashboard', headers=self.headers)
        review = await self.client.get('/api/review/tasks', headers=self.headers)
        for response in (badge, dashboard, review):
            self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertEqual(badge.json()['due_count'], 1)
        self.assertEqual(dashboard.json()['due_review_count'], 1)
        self.assertEqual(len(review.json()), 1)
        self.assertEqual(review.json()[0]['item_type'], 'question')


if __name__ == '__main__':
    unittest.main()
