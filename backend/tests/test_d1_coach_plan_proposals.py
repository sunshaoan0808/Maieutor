"""D1 Coach plan tools: model creates only alternatives, owner confirms exact tasks."""
import asyncio
import json
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path

import httpx
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.chat import ChatActionDraft, ChatConversation, ChatMessage
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User
from app.services.coach_drafts import create_action_draft
from app.services.user_today import user_today


class CoachPlanProposalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'coach-plans.db'}")
        async with self.engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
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
            owner=User(username='coach_planner',email='coach-planner@invalid.test',hashed_password='hash',locale='zh-CN')
            other=User(username='other_coach_user',email='other-coach@invalid.test',hashed_password='hash')
            db.add_all([owner,other]);await db.flush()
            self.uid,self.other=owner.id,other.id
            self.today=await user_today(db,self.uid)
            convo=ChatConversation(user_id=self.uid,title='Planning')
            foreign=ChatConversation(user_id=self.other,title='Foreign planning')
            db.add_all([convo,foreign]);await db.flush()
            self.conv_id,self.foreign_conv=convo.id,foreign.id
            self.turn=str(uuid.uuid4())
            db.add(ChatMessage(conversation_id=convo.id,role='assistant',turn_id=self.turn,
                               status='completed',content='Here are a few ways to learn.'))
            mat=Material(user_id=self.uid,title='Test book',content='# A\nText\n# B\nText\n# C\nText',file_type='md')
            db.add(mat);await db.flush()
            self.mid=mat.id
            chapters=[Chapter(material_id=mat.id,title=f'Chapter {i}',order_index=i,mastery_level=0)
                      for i in range(1,4)]
            db.add_all(chapters);await db.flush()
            self.cids=[ch.id for ch in chapters]
        self.headers=self.auth(self.uid)

    def auth(self,uid):
        return {'Authorization':'Bearer '+create_access_token({'sub':str(uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def counts(self):
        async with self.factory() as db:
            return (int(await db.scalar(select(func.count(Goal.id))) or 0),
                    int(await db.scalar(select(func.count(Task.id))) or 0))

    def chapter_options(self):
        return {
            'goal_title':'Learn this book', 'goal_description':'Finish three chapters',
            'material_id':self.mid,
            'options':[
                {'key':'a','label':'Steady','summary':'Three days per week',
                 'kind':'chapter_schedule','weekdays':[0,2,4],
                 'per_session':1, 'chapter_ids':self.cids},
                {'key':'b','label':'Weekend','summary':'Weekends are free',
                 'kind':'chapter_schedule','weekdays':[5,6],
                 'per_session':2, 'chapter_ids':self.cids},
            ], 'recommended_key':'b',
        }

    def custom_options(self):
        return {
            'goal_title':'Build 2 demos', 'goal_description':'Hands-on projects',
            'options':[
                {'key':'a','label':'Fast','summary':'Two project demos quickly',
                 'kind':'custom_tasks', 'tasks':[
                    {'title':'Build RAG demo','task_type':'practice',
                     'planned_date':(self.today+timedelta(days=1)).isoformat()},
                    {'title':'Add agent evaluation','task_type':'summarize',
                     'planned_date':(self.today+timedelta(days=2)).isoformat()},
                 ]},
                {'key':'b','label':'Relaxed','summary':'One demo per week',
                 'kind':'custom_tasks', 'tasks':[
                    {'title':'Prototype one demo','task_type':'learn',
                     'planned_date':(self.today+timedelta(days=7)).isoformat()},
                 ]},
            ], 'recommended_key':'a',
        }

    async def draft(self, args, *, turn=None, call=None, user=None, convo=None):
        return await create_action_draft(
            user or self.uid, convo or self.conv_id, turn or self.turn,
            call or str(uuid.uuid4()), 'propose_study_plan', args,
            sessionmaker=self.factory,
        )

    async def plan(self, pid):
        read=await self.client.get('/api/plan-proposals/'+str(pid),headers=self.headers)
        self.assertEqual(read.status_code,200,read.text)
        return read.json()

    async def preview(self,pid,key,adjustments=None):
        doc=await self.plan(pid)
        response=await self.client.post(f'/api/plan-proposals/{pid}/preview',
            json={'option_key':key,'revision':doc['revision'],
                  'adjustments':adjustments or {}},headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    async def confirm(self,pid,preview, *, headers=None):
        return await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            json={'revision':preview['revision'],'preview_hash':preview['preview_hash']},
            headers=headers or {**self.headers,'Idempotency-Key':str(uuid.uuid4())})

    async def test_chapter_tool_creates_options_no_goals_then_hash_bound_confirm(self):
        draft=await self.draft(self.chapter_options(),call='coach_a1')
        self.assertEqual(draft['intent'],'propose_study_plan')
        self.assertEqual(draft['status'],'pending')
        self.assertEqual(draft['result']['status'],'waiting_for_user')
        self.assertEqual(len(draft['result']['options']),2)
        pid=draft['result']['proposal_id']
        self.assertEqual((await self.plan(pid))['source'],'coach')
        self.assertEqual(await self.counts(),(0,0))
        reviewed=await self.preview(pid,'b',{'weekdays':[1,3],'per_session':2})
        self.assertEqual(len(reviewed['tasks']),3)
        self.assertEqual({__import__('datetime').date.fromisoformat(t['planned_date']).weekday()
                          for t in reviewed['tasks']},{1,3})
        self.assertEqual(await self.counts(),(0,0))
        result=await self.confirm(pid,reviewed)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(await self.counts(),(1,3))
        self.assertEqual([t['planned_date'] for t in result.json()['tasks']],
                         [t['planned_date'] for t in reviewed['tasks']])
        replay=await self.confirm(pid,reviewed)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json(),result.json())
        self.assertEqual(await self.counts(),(1,3))
        async with self.factory() as db:
            persisted=await db.get(ChatActionDraft,draft['id'])
            self.assertEqual(persisted.status,'confirmed')

    async def test_custom_no_material_two_options_only_selected_tasks_are_created(self):
        args=self.custom_options()
        item=await self.draft(args,call='coach_custom1')
        pid=item['result']['proposal_id']
        doc=await self.plan(pid)
        self.assertIsNone(doc['material_id'])
        first=await self.preview(pid,'a')
        self.assertEqual(len(first['tasks']),2)
        self.assertEqual(await self.counts(),(0,0))
        second=await self.preview(pid,'b',{'goal_title':'One demo, not two'})
        self.assertEqual(len(second['tasks']),1)
        self.assertEqual(await self.counts(),(0,0))
        stale=await self.confirm(pid,first)
        self.assertEqual(stale.status_code,409,stale.text)
        result=await self.confirm(pid,second)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(await self.counts(),(1,1))
        self.assertEqual(result.json()['goal']['title'],'One demo, not two')
        self.assertIsNone(result.json()['goal']['material_id'])
        self.assertEqual(result.json()['tasks'][0]['title'],'Prototype one demo')

    async def test_same_tool_call_idempotent_and_revised_card_supersedes_previous(self):
        args=self.chapter_options()
        first=await self.draft(args,call='tool_first')
        replay=await self.draft(args,call='tool_first')
        self.assertEqual(first['id'],replay['id'])
        self.assertEqual(first['result']['proposal_id'],replay['result']['proposal_id'])
        second=await self.draft(args,call='tool_second')
        self.assertNotEqual(first['result']['proposal_id'],second['result']['proposal_id'])
        old=await self.plan(first['result']['proposal_id'])
        self.assertEqual(old['status'],'superseded')
        attempt=await self.client.post(f"/api/plan-proposals/{old['id']}/preview",
            json={'revision':1,'option_key':'a','adjustments':{}},headers=self.headers)
        self.assertEqual(attempt.status_code,409,attempt.text)
        self.assertEqual(await self.counts(),(0,0))

    async def test_coach_draft_generic_confirmation_cannot_bypass_full_preview(self):
        draft=await self.draft(self.custom_options())
        endpoint=f"/api/chat/action-drafts/{draft['id']}/confirm"
        forbidden=await self.client.post(endpoint,headers=self.headers,json={})
        self.assertEqual(forbidden.status_code,409,forbidden.text)
        self.assertEqual(await self.counts(),(0,0))
        pid=draft['result']['proposal_id']
        doc=await self.plan(pid)
        self.assertEqual(doc['status'],'pending')

    async def test_generic_dismiss_also_dismisses_linked_plan(self):
        draft=await self.draft(self.custom_options())
        pid=draft['result']['proposal_id']
        dismissed=await self.client.post(f"/api/chat/action-drafts/{draft['id']}/dismiss",
                                         headers=self.headers)
        self.assertEqual(dismissed.status_code,200,dismissed.text)
        self.assertEqual((await self.plan(pid))['status'],'dismissed')
        self.assertEqual(await self.counts(),(0,0))

    async def test_other_user_cannot_read_or_confirm_model_plan(self):
        draft=await self.draft(self.custom_options())
        pid=draft['result']['proposal_id']
        foreign=self.auth(self.other)
        read=await self.client.get(f'/api/plan-proposals/{pid}',headers=foreign)
        self.assertEqual(read.status_code,404,read.text)
        preview=await self.client.post(f'/api/plan-proposals/{pid}/preview',
            headers=foreign,json={'revision':1,'option_key':'a'})
        self.assertEqual(preview.status_code,404,preview.text)
        confirm=await self.client.post(f'/api/plan-proposals/{pid}/confirm',
            headers={**foreign,'Idempotency-Key':str(uuid.uuid4())},
            json={'revision':1,'preview_hash':'0'*64})
        self.assertEqual(confirm.status_code,404,confirm.text)
        self.assertEqual(await self.counts(),(0,0))

    async def test_foreign_material_is_rejected_before_any_proposal(self):
        async with self.factory.begin() as db:
            foreign=Material(user_id=self.other,title='Foreign',content='Private')
            db.add(foreign);await db.flush();fid=foreign.id
        args=self.chapter_options()
        args['material_id']=fid
        with self.assertRaises(Exception):
            await self.draft(args)
        async with self.factory() as db:
            self.assertEqual(int(await db.scalar(select(func.count(StudyPlanProposal.id))) or 0),0)
        self.assertEqual(await self.counts(),(0,0))

    async def test_unverified_chapters_and_past_custom_dates_rejected(self):
        args=self.chapter_options()
        args['options'][0]['chapter_ids']=[999999]
        with self.assertRaises(Exception):
            await self.draft(args)
        custom=self.custom_options()
        custom['options'][0]['tasks'][0]['planned_date']=(self.today-timedelta(days=2)).isoformat()
        with self.assertRaises(Exception):
            await self.draft(custom)
        self.assertEqual(await self.counts(),(0,0))

    async def test_mixed_chapter_and_project_options_create_only_selected_tasks(self):
        args=self.chapter_options()
        args['options'][1]={
            'key':'b','label':'Practice first','summary':'Build a proof-of-concept',
            'kind':'custom_tasks','tasks':[
                {'title':'Build a notebook demo','task_type':'practice',
                 'planned_date':(self.today+timedelta(days=2)).isoformat()},
            ],
        }
        draft=await self.draft(args)
        pid=draft['result']['proposal_id']
        preview=await self.preview(pid,'b')
        self.assertEqual(len(preview['tasks']),1)
        self.assertEqual(preview['tasks'][0]['chapter_id'],None)
        self.assertEqual(await self.counts(),(0,0))
        done=await self.confirm(pid,preview)
        self.assertEqual(done.status_code,200,done.text)
        self.assertEqual(await self.counts(),(1,1))
        self.assertEqual(done.json()['tasks'][0]['title'],'Build a notebook demo')

    async def test_confirm_coach_plan_supersedes_open_material_page_draft(self):
        from app.services.study_plan_proposals import create_material_proposal
        async with self.factory.begin() as db:
            status,old,_=await create_material_proposal(db,self.uid,self.mid)
            self.assertEqual(status,'pending')
            old_id=old.id
        fresh=await self.draft(self.chapter_options())
        pid=fresh['result']['proposal_id']
        preview=await self.preview(pid,'a')
        confirmed=await self.confirm(pid,preview)
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        self.assertEqual((await self.plan(old_id))['status'],'superseded')
        self.assertEqual(await self.counts(),(1,3))

    async def test_conversation_history_retains_coach_proposal_reference(self):
        from app.services.coach_drafts import get_drafts_for_messages
        draft=await self.draft(self.custom_options())
        async with self.factory() as db:
            message_id=await db.scalar(select(ChatMessage.id).where(
                ChatMessage.conversation_id==self.conv_id,
                ChatMessage.turn_id==self.turn,
            ))
            history=await get_drafts_for_messages(db,self.uid,self.conv_id,[message_id])
        self.assertEqual(len(history[message_id]),1)
        self.assertEqual(history[message_id][0]['result']['proposal_id'],
                         draft['result']['proposal_id'])
        self.assertEqual(await self.counts(),(0,0))

    async def test_empty_weekdays_and_duplicate_custom_tasks_rejected(self):
        args=self.chapter_options()
        args['options'][0]['weekdays']=[]
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as caught:
            await self.draft(args)
        self.assertEqual(caught.exception.status_code,422)
        custom=self.custom_options()
        custom['options'][0]['tasks'].append(dict(custom['options'][0]['tasks'][0]))
        with self.assertRaises(HTTPException) as caught:
            await self.draft(custom)
        self.assertEqual(caught.exception.status_code,422)
        self.assertEqual(await self.counts(),(0,0))

    async def test_custom_tasks_past_local_day_refuses_preview(self):
        from unittest.mock import AsyncMock, patch
        draft=await self.draft(self.custom_options())
        pid=draft['result']['proposal_id']
        with patch('app.services.coach_plan_proposals.user_today',
                   new=AsyncMock(return_value=self.today+timedelta(days=4))):
            response=await self.client.post(f'/api/plan-proposals/{pid}/preview',
                headers=self.headers,json={'revision':1,'option_key':'a'})
        self.assertEqual(response.status_code,409,response.text)
        self.assertEqual(response.json()['detail']['code'],'PROPOSAL_STALE')
        self.assertEqual(await self.counts(),(0,0))

    async def test_model_receipt_remains_short_with_thirty_task_options(self):
        options=self.custom_options()
        tasks=[]
        for i in range(30):
            tasks.append({
                'title':f'Implementation project {i}: '+('Long explanation ' * 5),
                'description':'Document results and tests. ' * 20,
                'task_type':'practice',
                'planned_date':(self.today+timedelta(days=i+1)).isoformat(),
            })
        options['options'][0]['tasks']=tasks
        draft=await self.draft(options)
        receipt=json.dumps(draft,ensure_ascii=False)
        self.assertLess(len(receipt),1500)
        self.assertNotIn('Document results and tests',receipt)
        self.assertEqual(len(draft['result']['options']),2)
        self.assertEqual(await self.counts(),(0,0))
        async with self.factory() as db:
            row=await db.get(ChatActionDraft,draft['id'])
            self.assertEqual(len(json.loads(row.payload)['options'][0]['tasks']),30)
        seen=await self.plan(draft['result']['proposal_id'])
        self.assertEqual(len(seen['payload']['options'][0]['preview']['tasks']),30)

    async def test_concurrent_coach_proposals_latest_supersedes_first(self):
        a,b=await asyncio.gather(
            self.draft(self.custom_options(),call='parallel-1'),
            self.draft(self.custom_options(),call='parallel-2'),
        )
        self.assertNotEqual(a['result']['proposal_id'],b['result']['proposal_id'])
        async with self.factory() as db:
            rows=(await db.scalars(select(StudyPlanProposal).where(
                StudyPlanProposal.user_id==self.uid,
                StudyPlanProposal.source=='coach',
            ))).all()
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(row.status=='pending' for row in rows),1)
        self.assertEqual(sum(row.status=='superseded' for row in rows),1)
        self.assertEqual(await self.counts(),(0,0))

    async def test_existing_goal_changed_after_preview_rejects_confirm(self):
        async with self.factory.begin() as db:
            goal=Goal(user_id=self.uid,material_id=self.mid,title='Original goal',status='active')
            db.add(goal);await db.flush();gid=goal.id
        args=self.chapter_options()
        args['existing_goal_id']=gid
        draft=await self.draft(args)
        pid=draft['result']['proposal_id']
        checked=await self.preview(pid,'a')
        async with self.factory.begin() as db:
            goal=await db.get(Goal,gid)
            goal.title='Changed on another device'
        blocked=await self.confirm(pid,checked)
        self.assertEqual(blocked.status_code,409,blocked.text)
        self.assertEqual(await self.counts(),(1,0))


if __name__=='__main__':
    unittest.main()
