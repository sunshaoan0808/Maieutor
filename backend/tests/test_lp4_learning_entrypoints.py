"""LP4 and D1 end-to-end: source analysis only returns proposals, not Tasks."""
from __future__ import annotations

import asyncio
import tempfile
import unittest
import uuid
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
from app.models.study_plan_proposal import StudyPlanProposal
from app.models.user import User


class SourceAnalysisProposalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'lp4-api.db'}")
        async with self.engine.begin() as con:
            await con.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine,expire_on_commit=False)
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
            a=User(username='outline_main',email='outline-main@test.invalid',hashed_password='hash',locale='zh-CN')
            b=User(username='outline_other',email='outline-other@test.invalid',hashed_password='hash',locale='zh-CN')
            db.add_all([a,b]); await db.flush()
            self.uid,self.other=a.id,b.id
        self.headers={'Authorization':'Bearer '+create_access_token({'sub':str(self.uid),'token_version':0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def material(self,text,kind='md',user_id=None):
        async with self.factory.begin() as db:
            record=Material(user_id=user_id or self.uid,title='Textbook 30 parts',content=text,
                            file_type=kind,content_status='extracted')
            db.add(record); await db.flush()
            return record.id

    async def metrics(self):
        async with self.factory() as db:
            goals=int(await db.scalar(select(func.count(Goal.id))) or 0)
            tasks=int(await db.scalar(select(func.count(Task.id))) or 0)
            chapters=int(await db.scalar(select(func.count(Chapter.id))) or 0)
            proposals=int(await db.scalar(select(func.count(StudyPlanProposal.id))) or 0)
            return goals,tasks,chapters,proposals

    async def start(self,material_id,endpoint='start-learning'):
        return await self.client.post(f'/api/learning/materials/{material_id}/{endpoint}',headers=self.headers)

    async def test_long_markdown_handles_all_thirty_chapters_even_with_invalid_model_json(self):
        content=''.join(f'# Unit {i}\n'+('Source paragraph. '*235)+'\n' for i in range(1,31))
        self.assertGreater(len(content),100_000)
        mid=await self.material(content)
        provider=SimpleNamespace(chat=AsyncMock(return_value='invalid json'))
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            result=await self.start(mid)
        self.assertEqual(result.status_code,200,result.text)
        data=result.json()
        self.assertEqual(data['status'],'partial')
        self.assertEqual(data['ai'],'failed')
        self.assertEqual(data['chapter_count'],30)
        self.assertEqual(data['coverage']['chapters_with_points'],0)
        self.assertEqual(data['chapter_source'],'headings')
        self.assertGreater(data['proposal']['id'],0)
        self.assertEqual((await self.metrics())[:2],(0,0))
        self.assertLessEqual(provider.chat.await_count,4)
        async with self.factory() as db:
            chapters=(await db.scalars(select(Chapter).where(
                Chapter.material_id==mid).order_by(Chapter.order_index))).all()
            self.assertEqual(len(chapters),30)
            for index,chapter in enumerate(chapters,1):
                self.assertEqual(chapter.title,f'Unit {index}')
                self.assertTrue(content[chapter.source_start:chapter.source_end].startswith(f'# Unit {index}'))
        # Re-analysis can refresh missing chapter details but must not duplicate
        # a Goal, Task, Chapter, or pending proposal.
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            repeat=await self.start(mid)
        self.assertEqual(repeat.status_code,200,repeat.text)
        self.assertEqual(repeat.json()['proposal']['id'],data['proposal']['id'])
        self.assertEqual(await self.metrics(),(0,0,30,1))

    async def test_no_ai_configured_still_uses_deterministic_headings(self):
        mid=await self.material('# First\ncontent\n# Second\ncontent\n# Third\ncontent')
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(side_effect=RuntimeError('provider not configured'))):
            reply=await self.start(mid,endpoint='analyze')
        self.assertEqual(reply.status_code,200,reply.text)
        self.assertEqual(reply.json()['status'],'partial')
        self.assertEqual(reply.json()['ai'],'not_configured')
        self.assertEqual(reply.json()['chapter_count'],3)
        self.assertEqual(await self.metrics(),(0,0,3,1))

    async def test_valid_model_points_are_saved_without_creating_tasks(self):
        mid=await self.material('# First\nFirst details\n# Second\nSecond details\n# Third\nThird details')
        def reply(*args,**kwargs):
            import json
            return json.dumps({'chapters':[
                {'title':title,'key_points':['Key principle for '+title],
                 'question_types':['short_answer']} for title in ['First','Second','Third']
            ]})
        provider=SimpleNamespace(chat=AsyncMock(side_effect=reply))
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            response=await self.start(mid)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'ok')
        self.assertEqual(response.json()['ai'],'ok')
        self.assertEqual(response.json()['coverage']['chapters_with_points'],3)
        async with self.factory() as db:
            chapters=(await db.scalars(select(Chapter).where(Chapter.material_id==mid))).all()
            self.assertEqual(len(chapters),3)
            self.assertTrue(all('Key principle' in ch.content for ch in chapters))
        self.assertEqual((await self.metrics())[:2],(0,0))

    async def test_ai_discovered_titles_must_match_full_document_offsets(self):
        text=('Introduction with no numbered headings.\n'
              'Part alpha\nAlpha details\n'
              'Part beta\nBeta details\n'
              'Part gamma\nGamma details\n')
        mid=await self.material(text,'txt')
        provider=SimpleNamespace(chat=AsyncMock(side_effect=[
            '{"chapters":[{"title":"Part alpha"},{"title":"Part beta"},{"title":"Part gamma"},{"title":"Not in document"}]}',
            '{"chapters":[{"title":"Part alpha","key_points":["Alpha"]},{"title":"Part beta","key_points":["Beta"]},{"title":"Part gamma","key_points":["Gamma"]}]}'
        ]))
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            result=await self.start(mid)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['chapter_source'],'ai')
        self.assertEqual(result.json()['chapter_count'],3)
        async with self.factory() as db:
            chapters=(await db.scalars(select(Chapter).where(Chapter.material_id==mid))).all()
            self.assertEqual(len(chapters),3)
            for ch in chapters:
                self.assertEqual(text[ch.source_start:ch.source_end].splitlines()[0],ch.title)

    async def test_empty_scanned_document_short_circuits_without_model(self):
        mid=await self.material('',kind='pdf')
        model_call=AsyncMock()
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',new=model_call):
            response=await self.start(mid)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'no_text')
        model_call.assert_not_awaited()
        self.assertEqual(await self.metrics(),(0,0,0,0))

    async def test_unstructured_text_with_invalid_model_json_never_creates_goal(self):
        mid=await self.material(('This paragraph discusses the topic and gives examples. '*200),kind='txt')
        provider=SimpleNamespace(chat=AsyncMock(return_value='not json'))
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=provider)):
            response=await self.start(mid)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['status'],'no_chapters')
        self.assertEqual(await self.metrics(),(0,0,0,0))

    async def test_existing_curated_chapters_are_kept_on_unstructured_material(self):
        mid=await self.material('Simple text about a book with no title lines.',kind='txt')
        async with self.factory.begin() as db:
            db.add_all([Chapter(material_id=mid,title='Concept map one',order_index=1,content='Important concept'),
                        Chapter(material_id=mid,title='Concept map two',order_index=2)])
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(side_effect=RuntimeError('not configured'))):
            reply=await self.start(mid)
        self.assertEqual(reply.status_code,200,reply.text)
        self.assertEqual(reply.json()['chapter_count'],2)
        self.assertEqual(reply.json()['chapter_source'],'existing')
        self.assertEqual(await self.metrics(),(0,0,2,1))

    async def test_batch_still_only_writes_metadata_and_proposals(self):
        a=await self.material('# One\na\n# Two\nb\n# Three\nc')
        b=await self.material('# Four\na\n# Five\nb\n# Six\nc')
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(side_effect=RuntimeError('not configured'))):
            res=await self.client.post('/api/learning/materials/batch-start-learning',
                json={'material_ids':[a,b]},headers=self.headers)
        self.assertEqual(res.status_code,200,res.text)
        self.assertEqual(res.json()['total_tasks'],0)
        self.assertEqual(len(res.json()['results']),2)
        self.assertTrue(all(r['proposal']['id'] for r in res.json()['results']))
        self.assertEqual(await self.metrics(),(0,0,6,2))

    async def test_user_cannot_analyze_another_users_material(self):
        mid=await self.material('# One\na\n# Two\nb\n# Three\nc',user_id=self.other)
        result=await self.start(mid)
        self.assertEqual(result.status_code,404,result.text)
        self.assertEqual(await self.metrics(),(0,0,0,0))

    async def test_concurrent_double_start_reuses_one_pending_proposal(self):
        mid=await self.material('# One\na\n# Two\nb\n# Three\nc')
        with patch('app.services.material_learning_analysis.AIProviderFactory.create_provider',
                   new=AsyncMock(side_effect=RuntimeError('not configured'))):
            a,b=await asyncio.gather(self.start(mid),self.start(mid))
        self.assertEqual(a.status_code,200,a.text)
        self.assertEqual(b.status_code,200,b.text)
        self.assertEqual(a.json()['proposal']['id'],b.json()['proposal']['id'])
        self.assertEqual(await self.metrics(),(0,0,3,1))


if __name__=='__main__':
    unittest.main()
