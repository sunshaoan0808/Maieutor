"""A06: exclusive, owner-only StudySessions and lifecycle endpoints."""
from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.question import ReviewSchedule
from app.models.session import StudySession
from app.models.user import User
from app.services.study_session_service import expire_inactive_sessions
from app.utils.utc import utc_now_db


class A06StudySessionsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.engine=create_async_engine('sqlite+aiosqlite:///'+str(Path(self.temp.name)/'a06.db'))
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory=async_sessionmaker(self.engine, expire_on_commit=False)
        factory=self.factory
        async def get_db_override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db]=get_db_override
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test')
        async with self.factory.begin() as db:
            owner=User(username='a06-user',email='a06@study.test',hashed_password='hash')
            other=User(username='a06-other',email='a06-other@study.test',hashed_password='hash')
            db.add_all([owner,other]);await db.flush()
            self.user,self.other=owner.id,other.id
            mat=Material(user_id=self.user,title='A06 textbook',content='Title\nSome chapter content',file_type='md')
            db.add(mat);await db.flush();self.material=mat.id
            chapter=Chapter(material_id=mat.id,title='Concepts',order_index=0)
            db.add(chapter);await db.flush();self.chapter=chapter.id
            goal=Goal(user_id=self.user,material_id=mat.id,title='A06 course',status='active')
            other_goal=Goal(user_id=self.other,title='Foreign goal',status='active')
            db.add_all([goal,other_goal]);await db.flush()
            tasks=[Task(goal_id=goal.id,title='Study one',chapter_id=chapter.id,status='pending',task_type='learn'),
                   Task(goal_id=goal.id,title='Study two',chapter_id=chapter.id,status='pending',task_type='learn'),
                   Task(goal_id=other_goal.id,title='Not your task',status='pending')]
            db.add_all(tasks);await db.flush()
            self.first,self.second,self.foreign=(t.id for t in tasks)
        self.auth=self.headers(self.user)

    def headers(self,uid):
        return {'Authorization':'Bearer '+create_access_token({'sub':str(uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def start(self, task_id, source='today', headers=None):
        return await self.client.post('/api/study-sessions/start',
            headers=headers or self.auth,json={'task_id':task_id,'source':source})

    async def current(self):
        return await self.client.get('/api/study-sessions/current',headers=self.auth)

    async def test_focus_links_task_session_and_single_task_lookup_is_owned(self):
        own = await self.client.get(f'/api/goals/tasks/{self.first}', headers=self.auth)
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()['title'], 'Study one')
        foreign = await self.client.get(f'/api/goals/tasks/{self.foreign}', headers=self.auth)
        self.assertEqual(foreign.status_code, 404)
        payload = {'task_id': self.first, 'task_name': 'Study one', 'duration': 25,
                   'client_record_id': 'f5-task-focus'}
        focused = await self.client.post('/api/pomodoro/start', headers=self.auth, json=payload)
        self.assertEqual(focused.status_code, 200, focused.text)
        session_id = focused.json()['session_id']
        self.assertIsNotNone(session_id)
        self.assertEqual((await self.current()).json()['session']['id'], session_id)
        retry = await self.client.post('/api/pomodoro/start', headers=self.auth, json=payload)
        self.assertEqual(retry.json()['id'], focused.json()['id'])
        self.assertEqual(retry.json()['session_id'], session_id)
        independent = await self.client.post('/api/pomodoro/start', headers=self.auth,
            json={'task_name': 'Independent focus', 'duration': 5})
        self.assertIsNone(independent.json()['session_id'])
        self.assertEqual((await self.current()).json()['session']['id'], session_id)
        with patch('app.routers.pomodoro._refresh_profile_after_commit', new=AsyncMock()):
            ended = await self.client.put(f"/api/pomodoro/{focused.json()['id']}/complete",
                headers=self.auth, json={'completed': True, 'actual_duration': 25})
        self.assertEqual(ended.status_code, 200, ended.text)
        self.assertEqual(ended.json()['session_id'], session_id)
        current = (await self.current()).json()
        self.assertEqual(current['session']['id'], session_id)
        async with self.factory() as db:
            self.assertEqual((await db.get(Task, self.first)).status, 'in_progress')

    async def test_current_read_only_start_idempotent_and_versioned_task(self):
        empty=await self.current()
        self.assertEqual(empty.status_code,200,empty.text)
        self.assertIsNone(empty.json()['session'])
        first=await self.start(self.first)
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(first.json()['session']['task_id'],self.first)
        self.assertEqual(first.json()['task']['status'],'in_progress')
        self.assertEqual(first.json()['task']['sync_version'],2)
        sid=first.json()['session']['id']
        again=await self.start(self.first,source='materials')
        self.assertEqual(again.status_code,200,again.text)
        self.assertEqual(again.json()['session']['id'],sid)
        self.assertIsNone(again.json()['ended_session'])
        reading=await self.current()
        self.assertEqual(reading.json()['session']['id'],sid)
        self.assertEqual(reading.json()['task']['chapter_id'],self.chapter)
        self.assertEqual(reading.json()['task']['material_id'],self.material)
        self.assertGreaterEqual(reading.json()['elapsed_seconds'],0)
        async with self.factory() as db:
            self.assertEqual(await db.scalar(select(func.count(StudySession.id))),1)

    async def test_switch_task_only_one_active_and_previous_not_completed(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        changed=await self.start(self.second,source='goals')
        self.assertEqual(changed.status_code,200,changed.text)
        self.assertEqual(changed.json()['ended_session']['id'],sid)
        self.assertEqual(changed.json()['ended_session']['end_reason'],'switched')
        self.assertNotEqual(changed.json()['session']['id'],sid)
        active=await self.client.get('/api/study-sessions/active',headers=self.auth)
        self.assertEqual(len(active.json()),1)
        self.assertEqual(active.json()[0]['task_id'],self.second)
        async with self.factory() as db:
            old=await db.get(StudySession,sid)
            first_task=await db.get(Task,self.first)
            self.assertEqual(old.end_reason,'switched')
            self.assertEqual(first_task.status,'in_progress')

    async def test_concurrent_two_tasks_end_with_one_active(self):
        a,b=await asyncio.gather(self.start(self.first),self.start(self.second))
        self.assertEqual((a.status_code,b.status_code),(200,200),(a.text,b.text))
        async with self.factory() as db:
            live=(await db.scalars(select(StudySession).where(
                StudySession.user_id==self.user,StudySession.ended_at.is_(None)))).all()
            self.assertEqual(len(live),1)
            self.assertEqual(int(await db.scalar(select(func.count(StudySession.id))) or 0),2)

    async def test_invalid_or_foreign_session_does_not_expose_task(self):
        denied=await self.start(self.foreign)
        self.assertEqual(denied.status_code,404,denied.text)
        first=await self.start(self.first)
        sid=first.json()['id']
        foreign=self.headers(self.other)
        hidden=await self.client.get('/api/study-sessions/current',headers=foreign)
        self.assertIsNone(hidden.json()['session'])
        heartbeat=await self.client.post(f'/api/study-sessions/{sid}/heartbeat',headers=foreign)
        self.assertEqual(heartbeat.status_code,409,heartbeat.text)
        history=await self.client.get(f'/api/study-sessions/task/{self.first}',headers=foreign)
        self.assertEqual(history.status_code,404,history.text)

    async def test_heartbeat_and_pause_under_five_minutes_does_not_schedule_review(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        heartbeat=await self.client.post(f'/api/study-sessions/{sid}/heartbeat',headers=self.auth)
        self.assertEqual(heartbeat.status_code,200,heartbeat.text)
        pause=await self.client.post(f'/api/study-sessions/{sid}/complete',
                                     headers=self.auth,json={'reason':'paused'})
        self.assertEqual(pause.status_code,200,pause.text)
        self.assertEqual(pause.json()['end_reason'],'paused')
        self.assertEqual(pause.json()['recap']['end_reason'],'paused')
        self.assertIsNone((await self.current()).json()['session'])
        late_heartbeat=await self.client.post(f'/api/study-sessions/{sid}/heartbeat',headers=self.auth)
        self.assertEqual(late_heartbeat.status_code,409,late_heartbeat.text)
        repeat=await self.client.post(f'/api/study-sessions/{sid}/complete',
                                      headers=self.auth,json={'reason':'completed'})
        self.assertEqual(repeat.status_code,200,repeat.text)
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(ReviewSchedule.id))) or 0),0)
            task=await db.get(Task,self.first)
            self.assertEqual(task.status,'in_progress')

    async def test_pause_after_real_duration_schedules_chapter_review(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        async with self.factory.begin() as db:
            session=await db.get(StudySession,sid)
            session.started_at=utc_now_db()-timedelta(minutes=11)
            session.last_active_at=utc_now_db()
        done=await self.client.post(f'/api/study-sessions/{sid}/complete',
            headers=self.auth,json={'reason':'paused'})
        self.assertEqual(done.status_code,200,done.text)
        self.assertGreaterEqual(done.json()['recap']['minutes'],10)
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(ReviewSchedule.id))) or 0),1)
            task=await db.get(Task,self.first)
            self.assertEqual(task.status,'in_progress')

    async def test_completed_session_marks_task_done_without_duplicate_review(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        done=await self.client.post(f'/api/study-sessions/{sid}/complete',
            headers=self.auth,json={'reason':'completed'})
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(done.json()['end_reason'],'completed')
        self.assertEqual(done.json()['task']['status'],'completed')
        again=await self.client.post(f'/api/study-sessions/{sid}/complete',
            headers=self.auth,json={'reason':'completed'})
        self.assertEqual(again.status_code,200,again.text)
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(ReviewSchedule.id))) or 0),1)

    async def test_stale_current_is_read_only_and_worker_closes_at_last_activity(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        backdate=utc_now_db()-timedelta(hours=5)
        async with self.factory.begin() as db:
            old=await db.get(StudySession,sid)
            old.started_at=backdate
            old.last_active_at=backdate+timedelta(minutes=7)
        hidden=await self.current()
        self.assertIsNone(hidden.json()['session'])
        async with self.factory() as db:
            old=await db.get(StudySession,sid)
            self.assertIsNone(old.ended_at)
        async with self.factory() as db:
            count=await expire_inactive_sessions(db)
            self.assertEqual(count,1)
        async with self.factory() as db:
            old=await db.get(StudySession,sid)
            self.assertEqual(old.end_reason,'timeout')
            self.assertEqual(old.ended_at,old.last_active_at)
            self.assertEqual(int(await db.scalar(select(func.count(ReviewSchedule.id))) or 0),1)

    async def test_evaluation_success_ends_learning_session_after_save_only(self):
        start=await self.start(self.first)
        sid=start.json()['id']
        fake=SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
            'score':81, 'strengths':['correct','clear'], 'gaps':['minor gap'],
            'next_actions':['more examples'], 'verdict':'通过',
        })))
        with patch('app.routers.learning.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=fake)):
            assessed=await self.client.post('/api/learning/evaluate-output',
                headers=self.auth,json={'task_id':self.first,
                    'study_session_id':sid,'mark_task_completed':True,
                    'output_text':'I can now explain this chapter.'})
        self.assertEqual(assessed.status_code,200,assessed.text)
        self.assertEqual(assessed.json()['score'],81)
        self.assertEqual(assessed.json()['task']['status'],'completed')
        self.assertIsNone((await self.current()).json()['session'])
        log = await self.client.get(f'/api/study-sessions/task/{self.first}', headers=self.auth)
        self.assertEqual(log.json()[0]['recap']['evaluation']['score'], 81)
        async with self.factory() as db:
            old=await db.get(StudySession,sid)
            self.assertEqual(old.end_reason,'evaluated')
            self.assertIsNotNone(old.ended_at)

    async def test_evaluation_provider_failure_preserves_live_session(self):
        started=await self.start(self.first)
        sid=started.json()['id']
        with patch('app.routers.learning.AIProviderFactory.create_provider',
                   new=AsyncMock(side_effect=RuntimeError('provider unavailable'))):
            fail=await self.client.post('/api/learning/evaluate-output',headers=self.auth,
                json={'task_id':self.first,'study_session_id':sid,
                      'output_text':'My explanation'})
        self.assertEqual(fail.status_code,503,fail.text)
        self.assertEqual((await self.current()).json()['session']['id'],sid)
        async with self.factory() as db:
            self.assertIsNone((await db.get(StudySession,sid)).ended_at)

    async def test_evaluation_cannot_associate_other_task_or_foreign_session(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        denied=await self.client.post('/api/learning/evaluate-output',headers=self.auth,
            json={'task_id':self.second,'study_session_id':sid,
                  'output_text':'Should not run any model'})
        self.assertEqual(denied.status_code,404,denied.text)
        self.assertEqual((await self.current()).json()['session']['id'],sid)

    async def test_daily_task_includes_material_for_chapter_navigation(self):
        from app.services.user_today import user_today
        async with self.factory.begin() as db:
            first=await db.get(Task,self.first)
            first.planned_date=await user_today(db,self.user)
        from datetime import date as _date
        today=_date.today().isoformat()
        async with self.factory() as db:
            today=(await db.get(Task,self.first)).planned_date.isoformat()
        response=await self.client.get('/api/goals/tasks/daily',
            params={'day':today},headers=self.auth)
        self.assertEqual(response.status_code,200,response.text)
        entry=next(item for item in response.json() if item['id']==self.first)
        self.assertEqual(entry['material_id'],self.material)
        self.assertEqual(entry['chapter_id'],self.chapter)

    async def test_expired_session_complete_records_timeout_not_three_hours(self):
        first=await self.start(self.first)
        sid=first.json()['id']
        async with self.factory.begin() as db:
            old=await db.get(StudySession,sid)
            old.started_at=utc_now_db()-timedelta(hours=6)
            old.last_active_at=old.started_at+timedelta(minutes=2)
        done=await self.client.post(f'/api/study-sessions/{sid}/complete',
            headers=self.auth,json={'reason':'paused'})
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(done.json()['end_reason'],'timeout')
        self.assertLess(done.json()['recap']['minutes'],3)


if __name__=='__main__':unittest.main()
