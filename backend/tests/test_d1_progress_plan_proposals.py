"""D1: three Progress Engine bulk endpoints cannot mutate until approved preview."""
import asyncio
import tempfile
import unittest
import uuid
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
from app.models.question import Question
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User
from app.services.user_today import user_today


class ProgressProposalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'progress-proposal.db'}")
        async with self.engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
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
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test')
        async with self.factory.begin() as db:
            owner=User(username='progress_draft',email='progress-draft@test.invalid',hashed_password='hash')
            other=User(username='foreign_progress',email='foreign-progress@test.invalid',hashed_password='hash')
            db.add_all([owner,other]); await db.flush()
            self.uid=owner.id
            self.other=other.id
            mat=Material(user_id=owner.id,title='Book',content='# One\nA\n# Two\nB\n# Three\nC',file_type='md')
            db.add(mat); await db.flush()
            self.mid=mat.id
            chapters=[Chapter(material_id=mat.id,title=f'Chapter {i}',order_index=i,mastery_level=i*5)
                      for i in range(3)]
            db.add_all(chapters);await db.flush()
            self.cids=[ch.id for ch in chapters]
            db.add_all([Question(user_id=owner.id,chapter_id=ch.id,
                                 question_type='short_answer',content='Explain '+ch.title)
                        for ch in chapters])
            self.today=await user_today(db,self.uid)
        self.auth={'Authorization':'Bearer '+create_access_token({'sub':str(self.uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def metrics(self):
        async with self.factory() as db:
            return (int(await db.scalar(select(func.count(Goal.id))) or 0),
                    int(await db.scalar(select(func.count(Task.id))) or 0))

    async def preview(self,pid):
        response=await self.client.get(f'/api/plan-proposals/{pid}',headers=self.auth)
        self.assertEqual(response.status_code,200,response.text)
        post=await self.client.post(f'/api/plan-proposals/{pid}/preview',
            json={'revision':response.json()['revision'],
                  'option_key':'proposed','adjustments':{}},headers=self.auth)
        self.assertEqual(post.status_code,200,post.text)
        return post.json()

    async def confirm(self,pid,preview,key=None):
        return await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            json={'revision':preview['revision'],'preview_hash':preview['preview_hash']},
            headers={**self.auth,'Idempotency-Key':key or str(uuid.uuid4())})

    def route(self,path):
        return f'/api/learning/progress-engine/materials/{self.mid}/{path}'

    async def test_training_tasks_only_create_goal_and_tasks_after_confirm(self):
        first=await self.client.post(self.route('generate-training-tasks'),headers=self.auth,json={})
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(first.json()['created_task_count'],0)
        self.assertEqual(first.json()['status'],'pending')
        self.assertEqual(await self.metrics(),(0,0))
        pid=first.json()['proposal']['id']
        proposed=await self.preview(pid)
        self.assertEqual(len(proposed['tasks']),1)
        self.assertEqual(proposed['tasks'][0]['task_type'],'practice')
        self.assertEqual(await self.metrics(),(0,0))
        done=await self.confirm(pid,proposed)
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(await self.metrics(),(1,1))
        self.assertEqual(done.json()['tasks'][0]['planned_date'],self.today.isoformat())
        repeat=await self.confirm(pid,proposed)
        self.assertEqual(repeat.status_code,200,repeat.text)
        self.assertEqual(await self.metrics(),(1,1))
        another=await self.client.post(self.route('generate-training-tasks'),headers=self.auth,json={})
        self.assertEqual(another.json()['status'],'nothing_to_add')

    async def test_english_proposal_and_task_titles_are_localized(self):
        async with self.factory.begin() as db:
            user=await db.get(User,self.uid)
            user.locale='en-US'
        training=await self.client.post(self.route('generate-training-tasks'),headers=self.auth,json={})
        self.assertEqual(training.status_code,200,training.text)
        info=await self.client.get('/api/plan-proposals/'+str(training.json()['proposal']['id']),
                                   headers=self.auth)
        self.assertEqual(info.status_code,200,info.text)
        self.assertEqual(info.json()['payload']['options'][0]['label'],'Practice tasks')
        self.assertTrue(info.json()['payload']['options'][0]['preview']['tasks'][0]['title'].startswith('Practice '))
        week=await self.client.post(self.route('generate-7day-plan'),headers=self.auth)
        self.assertEqual(week.status_code,200,week.text)
        info=await self.client.get('/api/plan-proposals/'+str(week.json()['proposal']['id']),
                                   headers=self.auth)
        self.assertEqual(info.json()['payload']['options'][0]['label'],'7-day study plan')
        self.assertTrue(info.json()['payload']['options'][0]['preview']['tasks'][0]['title'].startswith('Day 1: '))
        self.assertEqual(await self.metrics(),(0,0))

    async def test_seven_day_requires_preview_and_no_duplicate_after_confirmation(self):
        response=await self.client.post(self.route('generate-7day-plan?days=7'),headers=self.auth)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(await self.metrics(),(0,0))
        proposed=await self.preview(response.json()['proposal']['id'])
        self.assertEqual(len(proposed['tasks']),7)
        self.assertEqual([t['planned_date'] for t in proposed['tasks']],
            [(self.today+timedelta(days=i)).isoformat() for i in range(7)])
        done=await self.confirm(response.json()['proposal']['id'],proposed)
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(await self.metrics(),(1,7))
        again=await self.client.post(self.route('generate-7day-plan?days=7'),headers=self.auth)
        self.assertEqual(again.status_code,200,again.text)
        self.assertEqual(again.json()['status'],'nothing_to_add')

    async def test_reschedule_skips_changed_task_on_confirmation(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.uid,material_id=self.mid,title='Learning',status='active')
            db.add(goal);await db.flush()
            gid=goal.id
            tasks=[Task(goal_id=gid,chapter_id=cid,title=f'Current {i}',
                        task_type='learn',status='pending',
                        planned_date=self.today+timedelta(days=20+i))
                   for i,cid in enumerate(self.cids)]
            db.add_all(tasks);await db.flush()
            ids=[task.id for task in tasks]
        start=await self.client.post(self.route('adaptive-replan'),
            headers=self.auth,json={'days':7,'focus_mode':'weak_first'})
        self.assertEqual(start.status_code,200,start.text)
        self.assertEqual(start.json()['status'],'pending')
        self.assertEqual(start.json()['rescheduled'],0)
        self.assertEqual(await self.metrics(),(1,3))
        pid=start.json()['proposal']['id']
        proposed=await self.preview(pid)
        self.assertEqual(len(proposed['tasks']),3)
        self.assertTrue(all('from_date' in item for item in proposed['tasks']))
        async with self.factory() as db:
            stored=await db.get(Task,ids[0]); self.assertEqual(stored.planned_date,self.today+timedelta(days=20))
        async with self.factory.begin() as db:
            other_device=await db.get(Task,ids[0]);other_device.planned_date=self.today+timedelta(days=60)
        confirmed=await self.confirm(pid,proposed)
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        self.assertEqual(confirmed.json()['rescheduled'],2)
        self.assertEqual(len(confirmed.json()['skipped']),1)
        self.assertEqual(confirmed.json()['skipped'][0]['task_id'],ids[0])
        async with self.factory() as db:
            unchanged=await db.get(Task,ids[0])
            self.assertEqual(unchanged.planned_date,self.today+timedelta(days=60))
            for tid in ids[1:]:
                moved=await db.get(Task,tid)
                self.assertLess(moved.planned_date,self.today+timedelta(days=7))
        self.assertEqual(await self.metrics(),(1,3))

    async def test_reschedule_without_existing_goal_does_not_create_anything(self):
        result=await self.client.post(self.route('adaptive-replan'),
            headers=self.auth,json={'days':7,'focus_mode':'balanced'})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['status'],'no_tasks')
        self.assertEqual(await self.metrics(),(0,0))

    async def test_all_three_operations_reject_foreign_material(self):
        async with self.factory.begin() as db:
            foreign=Material(user_id=self.other,title='Private book',content='SECRET')
            db.add(foreign);await db.flush();mid=foreign.id
        for kind in ('generate-training-tasks','generate-7day-plan','adaptive-replan'):
            route=f'/api/learning/progress-engine/materials/{mid}/{kind}'
            reply=await self.client.post(route,headers=self.auth,
                json={} if kind != 'generate-7day-plan' else None)
            self.assertEqual(reply.status_code,404,(kind,reply.text))
        self.assertEqual(await self.metrics(),(0,0))

    async def test_two_concurrent_training_requests_only_leave_latest_pending(self):
        a,b = await asyncio.gather(
            self.client.post(self.route('generate-training-tasks'), headers=self.auth, json={}),
            self.client.post(self.route('generate-training-tasks'), headers=self.auth, json={}),
        )
        self.assertEqual((a.status_code,b.status_code),(200,200),(a.text,b.text))
        self.assertEqual(await self.metrics(),(0,0))
        async with self.factory() as db:
            pending=(await db.scalars(select(StudyPlanProposal).where(
                StudyPlanProposal.user_id==self.uid,
                StudyPlanProposal.source=='training_tasks',
                StudyPlanProposal.status=='pending',
            ))).all()
            self.assertEqual(len(pending),1)

    async def test_old_draft_is_superseded_by_new_progress_suggestion(self):
        first=await self.client.post(self.route('generate-7day-plan'),headers=self.auth)
        second=await self.client.post(self.route('generate-7day-plan'),headers=self.auth)
        self.assertEqual(first.status_code,200,first.text)
        self.assertEqual(second.status_code,200,second.text)
        self.assertNotEqual(first.json()['proposal']['id'],second.json()['proposal']['id'])
        old=await self.client.get('/api/plan-proposals/'+str(first.json()['proposal']['id']),headers=self.auth)
        self.assertEqual(old.json()['status'],'superseded')
        attempt=await self.client.post(
            '/api/plan-proposals/'+str(first.json()['proposal']['id'])+'/preview',
            headers=self.auth, json={'revision':1,'option_key':'proposed'})
        self.assertEqual(attempt.status_code,409)


if __name__=='__main__':unittest.main()
