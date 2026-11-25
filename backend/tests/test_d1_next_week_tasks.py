"""D1 next-week scheduling respects learner weekdays and avoids chapter duplicates."""
import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.user import User
from app.services.user_today import user_today


class NextWeekTasksTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.engine=create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'next-week.db'}")
        async with self.engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        self.factory=async_sessionmaker(self.engine,expire_on_commit=False)
        factory=self.factory
        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db]=override
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test')
        async with self.factory.begin() as db:
            user=User(username='weekend_study',email='weekend-study@example.test',hashed_password='hash')
            db.add(user); await db.flush()
            self.uid=user.id
            self.today=await user_today(db,self.uid)
            mat=Material(user_id=self.uid,title='Weekend text',content='Book text',content_status='extracted')
            db.add(mat); await db.flush()
            chapters=[Chapter(material_id=mat.id,order_index=i,title=f'Chapter {i+1}') for i in range(8)]
            db.add_all(chapters); await db.flush()
            goal=Goal(user_id=self.uid,material_id=mat.id,title='Study on weekends',
                      status='active',plan_start_date=self.today,
                      plan_weekdays='5,6',plan_per_session=2,plan_study_days_per_week=2,
                      plan_current_chapter_id=chapters[1].id)
            db.add(goal); await db.flush()
            self.goal_id=goal.id
            db.add_all([
                Task(goal_id=goal.id,chapter_id=chapters[0].id,title='Already this week',
                     status='pending',planned_date=self.today-timedelta(days=3)),
                Task(goal_id=goal.id,chapter_id=chapters[1].id,title='Already next month',
                     status='pending',planned_date=self.today+timedelta(days=30)),
            ])
        self.headers={'Authorization':'Bearer '+create_access_token({'sub':str(self.uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def rows(self):
        async with self.factory() as db:
            return (await db.scalars(select(Task).where(Task.goal_id==self.goal_id).order_by(Task.id))).all()

    async def test_next_week_uses_saturday_sunday_only_and_no_duplicates_any_week(self):
        endpoint=f'/api/goals/{self.goal_id}/plan/next-week'
        response=await self.client.post(endpoint,headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['generated_tasks'],4)
        dates=[entry['planned_date'] for entry in response.json()['tasks']]
        self.assertEqual([__import__('datetime').date.fromisoformat(day).weekday() for day in dates],
                         [5,5,6,6])
        rows=await self.rows()
        self.assertEqual(len(rows),6)
        self.assertEqual(len({row.chapter_id for row in rows}),6)
        self.assertTrue(all(row.title.startswith('学习：') for row in rows[2:]))
        repeated=await self.client.post(endpoint,headers=self.headers)
        self.assertEqual(repeated.status_code,200,repeated.text)
        self.assertEqual(repeated.json()['generated_tasks'],0)
        self.assertEqual(len(await self.rows()),6)

    async def test_concurrent_next_week_clicks_create_exactly_one_batch(self):
        endpoint=f'/api/goals/{self.goal_id}/plan/next-week'
        a,b=await asyncio.gather(
            self.client.post(endpoint,headers=self.headers),
            self.client.post(endpoint,headers=self.headers),
        )
        self.assertEqual((a.status_code,b.status_code),(200,200),(a.text,b.text))
        self.assertEqual(sum(r.json()['generated_tasks'] for r in (a,b)),4)
        rows=await self.rows()
        self.assertEqual(len(rows),6)
        self.assertEqual(len({row.chapter_id for row in rows}),6)

    async def test_no_new_tasks_after_every_chapter_is_scheduled(self):
        async with self.factory.begin() as db:
            mat=await db.scalar(select(Material).where(Material.user_id==self.uid))
            chapters=(await db.scalars(select(Chapter).where(Chapter.material_id==mat.id).order_by(Chapter.order_index))).all()
            db.add_all([Task(goal_id=self.goal_id,chapter_id=ch.id,title='Already scheduled',
                             status='pending',planned_date=self.today+timedelta(days=30+i))
                        for i,ch in enumerate(chapters[2:])])
        response=await self.client.post(f'/api/goals/{self.goal_id}/plan/next-week',headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['generated_tasks'],0)
        self.assertEqual(len(await self.rows()),8)


if __name__=='__main__': unittest.main()
