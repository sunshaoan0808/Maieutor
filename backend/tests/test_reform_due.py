"""A1: compare executable IDs before counts, including after a real answer."""
from datetime import timedelta
from unittest import IsolatedAsyncioTestCase
from uuid import uuid4

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.material import Chapter, Material
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.user import User
from app.utils.utc import utc_now_db


class ReformDueTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(engine, expire_on_commit=False)

        async def override_db():
            async with self.factory.begin() as db:
                yield db

        app.dependency_overrides[get_db] = override_db
        self.addCleanup(app.dependency_overrides.pop, get_db)
        token = create_access_token({'sub': '1', 'token_version': 0})
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                        headers={'Authorization': f'Bearer {token}'})
        self.addAsyncCleanup(self.client.aclose)
        now = utc_now_db()
        past = now - timedelta(days=1)
        future = now + timedelta(days=1)
        async with self.factory.begin() as db:
            for uid in (1, 2):
                db.add(User(id=uid, username=f'user{uid}', email=f'u{uid}@example.com', hashed_password='hash'))
                db.add(Material(id=uid, user_id=uid, title='Book', content='Text'))
                db.add(Chapter(id=uid, material_id=uid, title=f'Chapter {uid}', content='Text'))
            for i in range(1, 6):
                db.add(Question(id=i, user_id=2 if i == 4 else 1, chapter_id=1, content='Why?', answer='A'))
                db.add(WrongQuestion(id=i, user_id=1, question_id=i, next_review_at=now,
                                     retracted_at=past if i == 2 else None))
            # Wrong #3 has no schedule. #5 has a stale due marker but a future schedule.
            db.add(AnkiCard(id=9, user_id=1, chapter_id=2, front='foreign', back='back', due_at=past))
            for i, date in enumerate((now, past, future), start=1):
                db.add(AnkiCard(id=i, user_id=1, front='front', back='back', due_at=date,
                                retracted_at=past if i == 2 else None))
            for i, (kind, target, date) in enumerate([
                ('reflection', 1, past), ('unknown', 1, past), ('anki_card', 1, past),
                ('question', 2, past), ('question', 4, past), ('question', 99, past),
                ('chapter', 2, past), ('chapter', 99, past), ('question', 5, future),
                ('question', 1, now), ('chapter', 1, now),
            ], start=1):
                db.add(ReviewSchedule(id=i, user_id=1, item_type=kind, item_id=target,
                                      scheduled_date=date, status='pending'))

    async def get(self, path):
        response = await self.client.get('/api/' + path)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_summary_uses_schedule_once_and_cards_separately(self):
        data = await self.get('review/summary')
        self.assertCountEqual([(i['kind'], i['id']) for i in data['items']],
                              [('card', 1), ('wrong', 1), ('task', 11)])
        self.assertEqual([data[k] for k in ('cards_due', 'wrong_due', 'tasks_due', 'total_due')], [1, 1, 1, 3])

    async def test_invalid_rows_do_not_consume_pages(self):
        for skip, expected in enumerate([10, 11]):
            page = await self.get(f'review/tasks?limit=1&skip={skip}')
            self.assertEqual([row['task_id'] for row in page], [expected])

    async def test_dashboard_badge_and_answer_roundtrip(self):
        for pending in ([10, 11], [11], []):
            tasks = await self.get('review/tasks')
            self.assertEqual([t['task_id'] for t in tasks], pending)
            dashboard = await self.get('learning/dashboard')
            self.assertEqual([a['item_id'] for a in dashboard['recommended_actions'] if a['type'] == 'review'], pending)
            self.assertEqual(dashboard['due_card_count'], 1)
            self.assertEqual(dashboard['due_review_count'], len(tasks))
            self.assertEqual((await self.get('review/due-count'))['due_count'], len(tasks))
            summary = await self.get('review/summary')
            self.assertEqual(summary['total_due'], len(tasks) + 1)
            self.assertEqual(summary['wrong_due'] + summary['tasks_due'], len(tasks))
            if pending:
                await self.get(f'review/{pending[0]}/content')
                result = await self.client.post(f'/api/review/tasks/{pending[0]}/complete', json={
                    'attempt_id': str(uuid4()), 'quality': 4, 'user_answer': 'A',
                    'expected_due_at': tasks[0]['scheduled_date'],
                })
                self.assertEqual(result.status_code, 200, result.text)
