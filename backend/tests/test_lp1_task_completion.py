"""LP1: all completion paths use one canonical event and defer chapter reviews."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter
from app.models.question import ReviewSchedule
from app.models.user import User
from app.services.user_today import user_today
from app.utils.utc import utc_now_db


class OneCompletionBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'lp1.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db] = override
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        async with self.factory.begin() as db:
            a = User(username='lp1_study', email='lp1-study@example.com', hashed_password='hash')
            b = User(username='lp1_other', email='lp1-other@example.com', hashed_password='hash')
            db.add_all([a, b])
            await db.flush()
            self.uid, self.other = int(a.id), int(b.id)
            today = await user_today(db, self.uid)
            ma = Material(user_id=self.uid, title='Learning material', content="# One\nSource")
            mb = Material(user_id=self.other, title='Other material', content="# B")
            db.add_all([ma, mb])
            await db.flush()
            chapters = [Chapter(material_id=ma.id, title=f'Part {i}') for i in range(1, 5)]
            foreign = Chapter(material_id=mb.id, title="Other part")
            db.add_all([*chapters, foreign])
            await db.flush()
            goal = Goal(user_id=self.uid, title='LP1 study', material_id=ma.id)
            db.add(goal)
            await db.flush()
            self.tasks = []
            self.chapters = []
            for idx, chapter in enumerate(chapters):
                task = Task(goal_id=goal.id, chapter_id=chapter.id, title=f'Learn {idx+1}',
                            planned_date=today, status='pending', task_type='learn')
                db.add(task)
                await db.flush()
                self.tasks.append(int(task.id))
                self.chapters.append(int(chapter.id))
            self.foreign = foreign.id
        self.headers = {"Authorization": "Bearer " + create_access_token({
            "sub": str(self.uid), "token_version": 0,
        })}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def review_for(self, chapter_id: int):
        async with self.factory() as db:
            return (await db.scalars(select(ReviewSchedule).where(
                ReviewSchedule.user_id == self.uid,
                ReviewSchedule.item_type == 'chapter',
                ReviewSchedule.item_id == chapter_id,
            ))).all()

    async def event_for(self, task_id: int):
        async with self.factory() as db:
            return (await db.scalars(select(LearningEvent).where(
                LearningEvent.user_id == self.uid,
                LearningEvent.event_type == "task.completed",
                LearningEvent.task_id == task_id,
            ))).all()

    async def assert_new_schedule_tomorrow(self, chapter_id: int):
        rows = await self.review_for(chapter_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].interval_days, 1)
        delta = rows[0].scheduled_date - utc_now_db()
        self.assertGreater(delta, timedelta(hours=23))
        self.assertLess(delta, timedelta(hours=25))
        return rows[0]

    async def test_goals_update_once_and_progress_does_not_double_count(self):
        task_id = self.tasks[0]
        self.assertFalse(await self.review_for(self.chapters[0]))
        updated = await self.client.put(f'/api/goals/tasks/{task_id}',
                                        json={'status': 'completed'}, headers=self.headers)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()['day_progress']['done'], 1)
        self.assertEqual(updated.json()['day_progress']['total'], 4)
        self.assertFalse(updated.json()['day_progress']['all_done_now'])
        await self.assert_new_schedule_tomorrow(self.chapters[0])
        events = await self.event_for(task_id)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].source, 'goals_router')
        twice = await self.client.put(f'/api/goals/tasks/{task_id}',
                                      json={'status': 'completed'}, headers=self.headers)
        self.assertEqual(twice.status_code, 200, twice.text)
        self.assertFalse(twice.json()['day_progress']['all_done_now'])
        self.assertEqual(len(await self.event_for(task_id)), 1)
        self.assertEqual(len(await self.review_for(self.chapters[0])), 1)
        rename = await self.client.put(f'/api/goals/tasks/{task_id}',
            json={'status': 'completed', 'title': 'Renamed completed chapter'}, headers=self.headers)
        self.assertEqual(rename.status_code, 200, rename.text)
        self.assertEqual(rename.json()['title'], 'Renamed completed chapter')
        async with self.factory() as db:
            self.assertEqual((await db.get(Task, task_id)).title, 'Renamed completed chapter')
        self.assertEqual(len(await self.event_for(task_id)), 1)

    async def test_evaluation_success_records_one_event_and_returns_task_version(self):
        task_id = self.tasks[1]
        provider = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
            'score': 86, 'strengths': ['clear'], 'gaps': [], 'next_actions': [],
            'verdict': '通过',
        })))
        with patch('app.routers.learning.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            res = await self.client.post('/api/learning/evaluate-output', json={
                'task_id': task_id, 'output_text': 'I learned the chapter carefully',
                'mark_task_completed': True,
            }, headers=self.headers)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['task']['status'], 'completed')
        self.assertGreaterEqual(res.json()['task']['sync_version'], 2)
        self.assertEqual(len(await self.event_for(task_id)), 1)
        self.assertEqual((await self.event_for(task_id))[0].source, 'evaluation')
        await self.assert_new_schedule_tomorrow(self.chapters[1])

    async def test_session_not_completed_by_default_and_explicit_complete_schedules_review(self):
        task_id = self.tasks[2]
        started = await self.client.post('/api/study-sessions/start',
                                         json={'task_id': task_id}, headers=self.headers)
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json()['task']['status'], 'in_progress')
        self.assertGreaterEqual(started.json()['task']['sync_version'], 2)
        # Default changed to False so merely ending a timer does not mark
        # arbitrary learning output as passed.
        session_id = started.json()['id']
        ended = await self.client.post(f'/api/study-sessions/{session_id}/complete',
                                       json={'summary': 'Initial study'}, headers=self.headers)
        self.assertEqual(ended.status_code, 200, ended.text)
        self.assertEqual(len(await self.event_for(task_id)), 0)
        # A06: a session paused immediately has no meaningful study duration.
        self.assertEqual(len(await self.review_for(self.chapters[2])), 0)
        async with self.factory() as db:
            self.assertEqual((await db.get(Task, task_id)).status, 'in_progress')
        # Separate real session explicitly opts in to completing the task.
        second = await self.client.post('/api/study-sessions/start',
                                        json={'task_id': task_id}, headers=self.headers)
        self.assertEqual(second.status_code, 200, second.text)
        accepted = await self.client.post(f"/api/study-sessions/{second.json()['id']}/complete",
                                          json={'mark_task_completed': True}, headers=self.headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(len(await self.event_for(task_id)), 1)
        self.assertEqual((await self.event_for(task_id))[0].source, 'study_session')
        # Explicit completion schedules review even below the five-minute threshold.
        await self.assert_new_schedule_tomorrow(self.chapters[2])

    async def test_evaluation_failure_does_not_create_review_or_completion(self):
        task_id = self.tasks[3]
        provider = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
            'score': 42, 'strengths': ['partly'], 'gaps': ['concept'], 'next_actions': ['review'], 'verdict': '需改进',
        })))
        with patch('app.routers.learning.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            result = await self.client.post('/api/learning/evaluate-output', json={
                'task_id': task_id, 'output_text': 'incomplete study',
                'mark_task_completed': True,
            }, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['task']['status'], 'in_progress')
        self.assertEqual(len(await self.event_for(task_id)), 0)
        self.assertEqual(len(await self.review_for(self.chapters[3])), 0)


if __name__ == '__main__':
    unittest.main()
