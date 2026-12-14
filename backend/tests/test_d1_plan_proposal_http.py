"""D1 multi-chapter proposal HTTP gates: preview is not a write, confirm is exact and once."""
import tempfile
import json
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
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User
from app.services.study_plan_proposals import create_material_proposal
from app.utils.utc import utc_now_db


class PlanProposalHttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'d1.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine,expire_on_commit=False)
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
            a=User(username='plan_owner',email='plan-owner@test.invalid',hashed_password='hash',locale='zh-CN')
            b=User(username='plan_other',email='plan-other@test.invalid',hashed_password='hash',locale='zh-CN')
            db.add_all([a,b]); await db.flush()
            self.user,self.other = a.id,b.id
            ma=Material(user_id=a.id,title='3 chapters',content='# A\nAlpha\n# B\nBeta\n# C\nGamma',content_status='extracted')
            db.add(ma); await db.flush()
            self.material_id=ma.id
            db.add_all([
                Chapter(material_id=ma.id,title=title,order_index=i,
                        source_start=i*10,source_end=(i+1)*10)
                for i,title in enumerate(['A','B','C'])
            ])
        self.headers=self.auth(self.user)

    def auth(self,uid):
        return {'Authorization':'Bearer '+create_access_token({'sub':str(uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def create(self):
        async with self.factory.begin() as db:
            status,row,_ = await create_material_proposal(db,self.user,self.material_id)
            return status,row.id if row else None

    async def counts(self):
        async with self.factory() as db:
            return (int(await db.scalar(select(func.count(Goal.id)))),
                    int(await db.scalar(select(func.count(Task.id)))))

    async def preview(self, proposal_id, **args):
        info=await self.client.get(f'/api/plan-proposals/{proposal_id}',headers=self.headers)
        assert info.status_code==200,info.text
        return await self.client.post(f'/api/plan-proposals/{proposal_id}/preview',
            json={'revision':info.json()['revision'],'option_key':'steady',
                  'adjustments':args},headers=self.headers)

    async def test_route_schedule_reuses_order_omits_skips_and_invalidates_old_previews(self):
        from app.services.material_workspace_service import _build_deterministic_dynamic_roadmap
        async with self.factory.begin() as db:
            mat = await db.get(Material, self.material_id)
            a, b, c = (await db.scalars(select(Chapter).order_by(Chapter.id))).all()
            c.title = '附录'
            route = _build_deterministic_dynamic_roadmap(mat.title, [b, a, c])
            route['generated_by'] = 'ai'
            mat.dynamic_roadmap_json = json.dumps(route)
        url = f'/api/learning/materials/{self.material_id}/route-schedule'
        payload = {'chapter_ids': [b.id, a.id]}
        denied = await self.client.post(url, json=payload, headers=self.auth(self.other))
        self.assertEqual(denied.status_code, 404)
        wrong = await self.client.post(url, json={'chapter_ids': [a.id, b.id, c.id]}, headers=self.headers)
        self.assertEqual(wrong.status_code, 409)
        draft = await self.client.post(url, json=payload, headers=self.headers)
        self.assertEqual(draft.status_code, 200, draft.text)
        pid = draft.json()['proposal_id']
        preview = (await self.preview(pid)).json()
        self.assertEqual([t['chapter_id'] for t in preview['tasks']], [b.id, a.id])
        self.assertEqual(await self.counts(), (0, 0))
        async with self.factory.begin() as db:
            (await db.get(Material, self.material_id)).dynamic_roadmap_json = None
        endpoint = f'/api/plan-proposals/{pid}/confirm'
        async def confirm(data):
            return await self.client.post(endpoint, json={'revision': data['revision'], 'preview_hash': data['preview_hash']},
                headers={**self.headers, 'Idempotency-Key': str(uuid.uuid4())})
        self.assertEqual((await confirm(preview)).status_code, 409)
        async with self.factory.begin() as db:
            (await db.get(Material, self.material_id)).dynamic_roadmap_json = json.dumps(route)
        response = await confirm(preview)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([t['chapter_id'] for t in response.json()['tasks']], [b.id, a.id])
        self.assertEqual((await self.client.post(url, json=payload, headers=self.headers)).json()['status'], 'already_planned')
        self.assertEqual(await self.counts(), (1, 2))

    async def test_preview_then_confirm_creates_only_visible_tasks_once(self):
        status,pid=await self.create()
        self.assertEqual(status,'pending')
        self.assertEqual(await self.counts(),(0,0))
        read=await self.client.get(f'/api/plan-proposals/{pid}',headers=self.headers)
        self.assertEqual(read.status_code,200,read.text)
        self.assertGreaterEqual(len(read.json()["payload"]["options"]),2)
        self.assertEqual(read.json()['payload']['chapters'][0]['estimate'],None)
        preview=await self.preview(pid,weekdays=[1,3],per_session=2)
        self.assertEqual(preview.status_code,200,preview.text)
        body=preview.json()
        self.assertEqual(len(body['tasks']),3)
        self.assertEqual({__import__('datetime').date.fromisoformat(t['planned_date']).weekday()
                          for t in body['tasks']},{1,3} if body['sessions']>1 else {1})
        self.assertEqual(await self.counts(),(0,0))
        key=str(uuid.uuid4())
        route=f'/api/plan-proposals/{pid}/confirm'
        payload={'revision':body['revision'],'preview_hash':body['preview_hash']}
        conf=await self.client.post(route,json=payload,headers={**self.headers,'Idempotency-Key':key})
        self.assertEqual(conf.status_code,200,conf.text)
        self.assertEqual([t['planned_date'] for t in conf.json()['tasks']],
                         [t['planned_date'] for t in body['tasks']])
        self.assertEqual(await self.counts(),(1,3))
        again=await self.client.post(route,json=payload,headers={**self.headers,'Idempotency-Key':key})
        self.assertEqual(again.status_code,200,again.text)
        self.assertEqual(again.json(),conf.json())
        different_key=await self.client.post(route,json=payload,headers={**self.headers,
                                                                        'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(different_key.status_code,200,different_key.text)
        self.assertEqual(await self.counts(),(1,3))
        async with self.factory.begin() as db:
            status,_,result=await create_material_proposal(db,self.user,self.material_id)
            self.assertEqual(status,'already_planned')
            self.assertEqual(result['goal_id'],conf.json()['goal_id'])

    async def test_confirm_without_preview_or_idempotency_header_rejected(self):
        _,pid=await self.create()
        missing=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
                    json={'revision':1,'preview_hash':'0'*64},headers=self.headers)
        self.assertEqual(missing.status_code,400,missing.text)
        no_preview=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
                    json={'revision':1,'preview_hash':'0'*64},
                    headers={**self.headers,'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(no_preview.status_code,409,no_preview.text)
        self.assertEqual(await self.counts(),(0,0))

    async def test_two_users_cannot_read_preview_confirm_or_dismiss_each_others_plan(self):
        _,pid=await self.create()
        headers=self.auth(self.other)
        for method,url,json_body in [
            ('GET',f'/api/plan-proposals/{pid}',None),
            ('POST',f'/api/plan-proposals/{pid}/preview',
                {'revision':1,'option_key':'steady','adjustments':{}}),
            ('POST',f'/api/plan-proposals/{pid}/dismiss',None),
            ('POST',f'/api/plan-proposals/{pid}/confirm',
                {'revision':1,'preview_hash':'0'*64}),
        ]:
            reply=await self.client.request(method,url,json=json_body,
                headers={**headers,'Idempotency-Key':str(uuid.uuid4())})
            self.assertEqual(reply.status_code,404,(method,url,reply.text))
        self.assertEqual(await self.counts(),(0,0))

    async def test_mutated_chapter_invalidates_preview_and_confirmation(self):
        _,pid=await self.create()
        preview=await self.preview(pid)
        self.assertEqual(preview.status_code,200,preview.text)
        async with self.factory.begin() as db:
            chapter=await db.scalar(select(Chapter).where(Chapter.material_id==self.material_id).limit(1))
            chapter.title='Changed heading'
        result=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
                   json={'revision':preview.json()['revision'],
                         'preview_hash':preview.json()['preview_hash']},
                   headers={**self.headers,'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(result.status_code,409,result.text)
        self.assertEqual(result.json()['detail']['code'],'PROPOSAL_STALE')
        self.assertEqual(await self.counts(),(0,0))

    async def test_get_expired_proposal_is_read_only_and_preview_rejected(self):
        _,pid=await self.create()
        async with self.factory.begin() as db:
            row=await db.get(StudyPlanProposal,pid)
            row.expires_at=utc_now_db()-timedelta(days=1)
        response=await self.client.get(f'/api/plan-proposals/{pid}',headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'expired')
        async with self.factory() as db:
            self.assertEqual((await db.get(StudyPlanProposal,pid)).status,'pending')
        preview=await self.preview(pid)
        self.assertEqual(preview.status_code,409,preview.text)

    async def test_existing_goal_plan_only_prepares_proposal_until_confirmation(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.user,material_id=self.material_id,
                      title='My existing goal',status='active')
            db.add(goal)
            await db.flush()
            goal_id=goal.id
        post=await self.client.post(f'/api/goals/{goal_id}/plan',
                                   json={'total_days':14,'study_days_per_week':5},
                                   headers=self.headers)
        self.assertEqual(post.status_code,200,post.text)
        self.assertEqual(post.json()['status'],'pending')
        self.assertEqual(post.json()['generated_tasks'],0)
        pid=post.json()['proposal']['id']
        self.assertEqual(await self.counts(),(1,0))
        read=await self.client.get(f'/api/plan-proposals/{pid}',headers=self.headers)
        self.assertEqual(read.status_code,200,read.text)
        self.assertEqual(read.json()['source'],'goal_replan')
        self.assertEqual(read.json()['goal_id'],goal_id)
        preview=await self.preview(pid,weekdays=[0,2,4])
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertEqual(await self.counts(),(1,0))
        create=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            json={'revision':preview.json()['revision'],
                  'preview_hash':preview.json()['preview_hash']},
            headers={**self.headers,'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(create.status_code,200,create.text)
        self.assertEqual(create.json()['goal_id'],goal_id)
        self.assertEqual(await self.counts(),(1,3))
        redundant=await self.client.post(f'/api/goals/{goal_id}/plan',
            json={'total_days':14,'study_days_per_week':5},headers=self.headers)
        self.assertEqual(redundant.status_code,200,redundant.text)
        self.assertEqual(redundant.json()['status'],'already_planned')
        self.assertEqual(await self.counts(),(1,3))

    async def test_goal_plan_cannot_rename_existing_goal_before_user_confirms(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.user,material_id=self.material_id,
                      title='Original title',status='active')
            db.add(goal);await db.flush();gid=goal.id
        start=await self.client.post(f'/api/goals/{gid}/plan',
            json={'total_days':14,'study_days_per_week':5},headers=self.headers)
        self.assertEqual(start.status_code,200,start.text)
        pid=start.json()['proposal']['id']
        preview=await self.preview(pid,goal_title='Renamed with confirmation')
        self.assertEqual(preview.status_code,200,preview.text)
        async with self.factory() as db:
            pending=await db.get(Goal,gid)
            self.assertEqual(pending.title,'Original title')
            self.assertIsNone(pending.plan_weekdays)
        done=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            json={'revision':preview.json()['revision'],
                  'preview_hash':preview.json()['preview_hash']},
            headers={**self.headers,'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(done.json()['goal']['title'],'Renamed with confirmation')
        async with self.factory() as db:
            goal=await db.get(Goal,gid)
            self.assertEqual(goal.title,'Renamed with confirmation')
            self.assertEqual(goal.plan_weekdays,'0,1,2,3,4')

    async def test_goal_replan_only_proposes_chapters_without_tasks(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.user,material_id=self.material_id,
                      title='Partial book',status='active')
            db.add(goal);await db.flush();gid=goal.id
            first=await db.scalar(select(Chapter).where(
                Chapter.material_id==self.material_id).order_by(Chapter.order_index))
            db.add(Task(goal_id=gid,chapter_id=first.id,
                        title='Already planned',status='pending'))
        post=await self.client.post(f'/api/goals/{gid}/plan',
            json={'total_days':14,'study_days_per_week':5},headers=self.headers)
        self.assertEqual(post.status_code,200,post.text)
        pid=post.json()['proposal']['id']
        read=await self.client.get(f'/api/plan-proposals/{pid}',headers=self.headers)
        self.assertEqual(read.status_code,200,read.text)
        titles=[chapter['title'] for chapter in read.json()['payload']['chapters']]
        self.assertEqual(titles,['B','C'])
        self.assertEqual(await self.counts(),(1,1))
        preview=await self.preview(pid)
        self.assertEqual(preview.status_code,200,preview.text)
        self.assertEqual(len(preview.json()['tasks']),2)

    async def test_goal_plan_fails_for_foreign_goal_before_it_can_make_a_draft(self):
        async with self.factory.begin() as db:
            other_goal=Goal(user_id=self.other,material_id=self.material_id,
                            title='Not mine',status='active')
            db.add(other_goal);await db.flush(); gid=other_goal.id
        response=await self.client.post(f'/api/goals/{gid}/plan',
            json={'total_days':14,'study_days_per_week':5},headers=self.headers)
        self.assertEqual(response.status_code,404,response.text)
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(StudyPlanProposal.id)))) ,0)

    async def test_change_existing_goal_after_preview_blocks_late_confirm(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.user,material_id=self.material_id,
                      title='My goal',status='active')
            db.add(goal);await db.flush();gid=goal.id
        ready=await self.client.post(f'/api/goals/{gid}/plan',
            json={'total_days':14,'study_days_per_week':5},headers=self.headers)
        pid=ready.json()['proposal']['id']
        checked=await self.preview(pid)
        self.assertEqual(checked.status_code,200,checked.text)
        async with self.factory.begin() as db:
            changed=await db.get(Goal,gid)
            changed.title='Goal updated in another tab'
        try_it=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            json={'revision':checked.json()['revision'],
                  'preview_hash':checked.json()['preview_hash']},
            headers={**self.headers,'Idempotency-Key':str(uuid.uuid4())})
        self.assertEqual(try_it.status_code,409,try_it.text)
        self.assertEqual(await self.counts(),(1,0))

    async def test_dismiss_disables_preview_and_confirm(self):
        _,pid=await self.create()
        removed=await self.client.post(f'/api/plan-proposals/{pid}/dismiss',headers=self.headers)
        self.assertEqual(removed.status_code,200,removed.text)
        self.assertEqual(removed.json()['status'],'dismissed')
        result=await self.client.post(f'/api/plan-proposals/{pid}/preview',
                   json={'revision':1,'option_key':'steady'},headers=self.headers)
        self.assertEqual(result.status_code,409,result.text)
        self.assertEqual(await self.counts(),(0,0))


if __name__=='__main__':
    unittest.main()
