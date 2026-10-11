"""SQL-only user-visible Coach closure: real evidence, provenance and isolation."""
import asyncio
import os
import uuid
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app.models
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, func, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.user import User
from app.models.pomodoro import Pomodoro
from app.models.coach import CoachPreference, CoachNudge, CoachActionAttempt, CoachSkillStats
from app.models.learning_event import LearningEvent
from app.models.understanding import UnderstandingPreference, BehavioralHypothesis, HypothesisRevision, Experience
from app.routers.coach import router as coach_router
from app.routers.understanding import router as understanding_router
from app.schemas.understanding import Candidate, CandidateBatch, HypothesisReview
from app.services.coach_action_service import create_coach_nudge
from app.services.coach_action_attempt_service import start_coach_action_attempt, bind_coach_attempt_to_domain_event, get_coach_nudge_replay, expire_due_coach_nudges
from app.services.coach_feedback_service import record_coach_feedback
from app.services.coach_skills.base import CoachSkillResult
from app.services.experience_service import refresh_experiences
from app.services.hypothesis_service import save_candidates, review_hypothesis
from app.services.learning_event_service import record_learning_event
from app.utils.utc import utc_now_db


class CoachUnderstandingLoopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        url = os.environ.get('MNEMOX_COACH_TEST_POSTGRES_URL', '')
        self.pg_admin = None
        if url:
            parsed = make_url(url)
            if parsed.host not in {'127.0.0.1', 'localhost', '::1'} or not (parsed.database or '').startswith('mnemox_memory_test'):
                raise RuntimeError('Coach tests require a loopback disposable mnemox_memory_test database')
            self.pg_schema = 'coach_test_' + uuid.uuid4().hex
            self.pg_admin = create_async_engine(url)
            async with self.pg_admin.begin() as conn:
                await conn.execute(text(f'CREATE SCHEMA "{self.pg_schema}"'))
            self.engine = create_async_engine(url, connect_args={'server_settings': {
                'search_path': self.pg_schema, 'lock_timeout': '5000', 'statement_timeout': '10000'}})
        else:
            self.engine = create_async_engine(f'sqlite+aiosqlite:///{Path(self.temp.name)/"loop.db"}')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.now = utc_now_db()
        async with self.factory() as db:
            users = [User(username=n, email=n+'@test.invalid', hashed_password='x') for n in ['owner', 'other']]
            db.add_all(users); await db.flush()
            self.uid, self.other = [u.id for u in users]
            db.add_all([CoachPreference(user_id=self.uid, time_zone='UTC'),
                        UnderstandingPreference(user_id=self.uid, analysis_enabled=True, graph_enabled=False, consume_enabled=True)])
            await db.commit()
        self.app = FastAPI()
        self.app.include_router(coach_router, prefix='/api/coach')
        self.app.include_router(understanding_router, prefix='/api/understanding')
        async def db_override():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except BaseException:
                    await db.rollback()
                    raise
        self.app.dependency_overrides[get_db] = db_override
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url='http://test')

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        if self.pg_admin is not None:
            async with self.pg_admin.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA "{self.pg_schema}" CASCADE'))
            await self.pg_admin.dispose()
        self.temp.cleanup()

    def focus(self, at, **overrides):
        data = dict(user_id=self.uid, time_basis='utc', record_origin='recorded',
                    started_at=at-timedelta(minutes=25), ended_at=at, created_at=at-timedelta(minutes=25),
                    duration=25, planned_duration=25, actual_duration=25, completed=True, note='先画图再学习矩阵')
        data.update(overrides)
        return Pomodoro(**data)

    async def seed(self, db):
        cutoff = self.now - timedelta(days=2)
        db.add(self.focus(cutoff))
        await db.flush()
        live, _ = await refresh_experiences(db, self.uid, now=cutoff)
        row = live[0]
        candidate = Candidate(statement='画图后可能更容易完成矩阵任务', context='已记录的矩阵学习情境',
            support=[{'id': row.id, 'version': row.source_version, 'quote': 'completed'}],
            unknowns=['未记录的情况未知'], next_signal='未来独立学习是否完成',
            prospective_test={'scope': [], 'outcome': {'field':'outcome', 'op':'eq', 'value':'completed'}, 'description':'未来完成记录'})
        saved = await save_candidates(db, self.uid, CandidateBatch(candidates=[candidate]), live, cutoff=cutoff, model='controlled-test')
        h = await db.get(BehavioralHypothesis, saved['accepted'][0])
        n = await create_coach_nudge(db, self.uid, event_id=None, skill_id='restart_after_interruption', policy={},
            result=CoachSkillResult(title='画出一个矩阵例子', body='先试五分钟', route='/pomodoro',
                suggested_action={'type': 'start_focus'}, explainability={'sources': [
                    {'type': 'hypothesis', 'id': h.id, 'version': str(h.version)}]}))
        return h, n, row

    async def test_domain_completion_reassesses_replay_and_retry_once(self):
        async with self.factory() as db:
            h, n, evidence = await self.seed(db)
            snapshot = n['explainability']['understanding_snapshot']['hypotheses'][0]
            self.assertEqual(snapshot['version'], h.version)
            self.assertEqual(snapshot['evidence'], [{'id': evidence.id, 'version': evidence.source_version}])
            original = h.version
            await db.commit()
        start = (await self.client.post(f"/api/coach/nudges/{n['id']}/start")).json()
        retry = (await self.client.post(f"/api/coach/nudges/{n['id']}/start")).json()
        self.assertEqual(start['attempt']['id'], retry['attempt']['id'])
        async with self.factory() as db:
            p = self.focus(self.now-timedelta(minutes=1))
            db.add(p); await db.flush()
            event = await record_learning_event(db, self.uid, 'pomodoro.completed', source='pomodoro',
                payload={'pomodoro_id': p.id, 'coach_action_attempt_id': start['attempt']['id']})
            await bind_coach_attempt_to_domain_event(db, self.uid, start['attempt']['id'],
                event_id=event['id'], event_type='pomodoro.completed', outcome='completed')
            again = await bind_coach_attempt_to_domain_event(db, self.uid, start['attempt']['id'],
                event_id=event['id'], event_type='pomodoro.completed', outcome='completed')
            self.assertTrue(again['idempotent'])
            await db.commit()
        replay = (await self.client.get(f"/api/coach/nudges/{n['id']}/replay")).json()['understanding']
        item = replay['hypotheses'][0]
        self.assertEqual(item['generated_version'], original)
        self.assertEqual(item['current']['status'], 'observing')
        self.assertEqual(item['current']['support_groups'], 1)
        self.assertFalse(item['current']['verified'])
        self.assertEqual(len(replay['reassessments']), 1)
        self.assertTrue(replay['reassessments'][0]['hypotheses'][0]['changed'])
        history = (await self.client.get(f"/api/understanding/hypotheses/{h.id}/history")).json()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]['reason'], 'evidence_reassessment')
        # A user correction must win over later automated reevaluation.
        current = item['current']['version']
        review = await self.client.post(f'/api/understanding/hypotheses/{h.id}/review',
            json={'version': current, 'action': 'correct', 'correction': '只适用于熟悉的题目'})
        self.assertEqual(review.status_code, 200)
        stale = await self.client.post(f'/api/understanding/hypotheses/{h.id}/review',
            json={'version': current, 'action': 'ignore'})
        self.assertEqual(stale.status_code, 409)

    async def test_manual_completion_is_not_mastery_or_independent_support(self):
        async with self.factory() as db:
            h, n, _ = await self.seed(db)
            await start_coach_action_attempt(db, self.uid, n['id'])
            response = await record_coach_feedback(db, self.uid, n['id'], 'completed')
            self.assertEqual(h.assessment['support_groups'], 0)
            self.assertEqual(h.status, 'candidate')
            self.assertFalse(response['understanding_reassessment']['mastery_evidence'])
            self.assertEqual(response['understanding_reassessment']['source'], 'learner_report')
            self.assertEqual(await db.scalar(select(func.count(HypothesisRevision.id))), 1)

    async def test_no_response_is_unknown_and_opt_out_stops_analysis(self):
        async with self.factory() as db:
            h, n, _ = await self.seed(db)
            await start_coach_action_attempt(db, self.uid, n['id'])
            await expire_due_coach_nudges(db, self.uid, now=self.now+timedelta(days=2))
            replay = await get_coach_nudge_replay(db, self.uid, n['id'])
            self.assertFalse(replay['understanding']['outcome_known'])
            self.assertEqual(h.assessment['counter_groups'], 0)
            pref = await db.get(UnderstandingPreference, self.uid)
            pref.analysis_enabled = False
            result = await record_coach_feedback(db, self.uid, n['id'], 'too_hard')
            self.assertEqual(result['understanding_reassessment']['state'], 'analysis_disabled')
            self.assertEqual(h.version, 1)

    async def test_cross_user_snapshot_event_and_replay_blocked(self):
        async with self.factory() as db:
            h, n, _ = await self.seed(db)
            started = await start_coach_action_attempt(db, self.uid, n['id'])
            foreign = await record_learning_event(db, self.other, 'pomodoro.completed', source='test')
            with self.assertRaises(ValueError):
                await bind_coach_attempt_to_domain_event(db, self.uid, started['attempt']['id'],
                    event_id=foreign['id'], event_type='pomodoro.completed', outcome='completed')
            self.assertIsNone(await get_coach_nudge_replay(db, self.other, n['id']))
            db.add(UnderstandingPreference(user_id=self.other, analysis_enabled=True, consume_enabled=True))
            await db.flush()
            from app.services.coach_understanding_service import snapshot_coach_understanding
            snap = await snapshot_coach_understanding(db, self.other, [{'type':'hypothesis','id':h.id,'version':h.version}])
            self.assertEqual(snap['hypotheses'], [])

    async def test_changed_evidence_redacts_old_suggestion_snapshot(self):
        async with self.factory() as db:
            h, n, _ = await self.seed(db)
            p = await db.scalar(select(Pomodoro).where(Pomodoro.user_id == self.uid))
            p.note = '已纠正的原始记录'
            await db.flush()
            replay = await get_coach_nudge_replay(db, self.uid, n['id'])
            self.assertTrue(replay['understanding']['hypotheses'][0]['redacted'])
            self.assertNotIn('statement', replay['understanding']['hypotheses'][0])

    async def test_reassessment_obeys_callers_rollback(self):
        async with self.factory() as db:
            h, n, _ = await self.seed(db)
            await db.commit()
        async with self.factory() as db:
            await start_coach_action_attempt(db, self.uid, n['id'])
            db.add(self.focus(self.now-timedelta(minutes=1)))
            await db.flush()
            await record_coach_feedback(db, self.uid, n['id'], 'completed')
            self.assertEqual((await db.get(BehavioralHypothesis, h.id)).version, 2)
            await db.rollback()
        async with self.factory() as db:
            self.assertEqual((await db.get(BehavioralHypothesis, h.id)).version, 1)
            self.assertEqual(await db.scalar(select(func.count(CoachActionAttempt.id))), 0)
            self.assertEqual(await db.scalar(select(func.count(HypothesisRevision.id))), 1)


    async def test_rating_and_snooze_retries_do_not_double_count(self):
        for outcome in ['later', 'snoozed', 'dismissed', 'too_disruptive', 'too_hard', 'too_easy', 'irrelevant', 'not_my_style']:
            with self.subTest(outcome=outcome):
                async with self.factory() as db:
                    _, n, _ = await self.seed(db)
                    first = await record_coach_feedback(db, self.uid, n['id'], outcome)
                    before = dict(first['learning_stats'])
                    count_before = await db.scalar(select(func.count(LearningEvent.id)))
                    second = await record_coach_feedback(db, self.uid, n['id'], outcome)
                    self.assertTrue(second['idempotent'])
                    self.assertEqual(second['understanding_reassessment'], first['understanding_reassessment'])
                    stats = await db.scalar(select(CoachSkillStats).where(CoachSkillStats.user_id == self.uid))
                    for key, value in before.items():
                        if key.endswith('_count') or key.endswith('_score'):
                            self.assertEqual(getattr(stats, key), value, key)
                    self.assertEqual(await db.scalar(select(func.count(LearningEvent.id))), count_before)

    async def test_concurrent_rating_retry_is_counted_once(self):
        async with self.factory() as db:
            _, n, _ = await self.seed(db)
            await db.commit()
        async def rate():
            async with self.factory() as db:
                result = await record_coach_feedback(db, self.uid, n['id'], 'too_hard')
                await db.commit()
                return result
        results = await asyncio.gather(rate(), rate())
        self.assertEqual(sum(bool(r.get('idempotent')) for r in results), 1)
        async with self.factory() as db:
            stats = await db.scalar(select(CoachSkillStats).where(CoachSkillStats.user_id == self.uid))
            self.assertEqual(stats.too_hard_count, 1)

    async def test_legacy_completed_attempt_remains_known_without_reassessment(self):
        async with self.factory() as db:
            _, n, _ = await self.seed(db)
            await start_coach_action_attempt(db, self.uid, n['id'])
            await record_coach_feedback(db, self.uid, n['id'], 'completed')
            events = (await db.scalars(select(LearningEvent).where(LearningEvent.user_id == self.uid))).all()
            for event in events:
                payload = dict(event.event_data or {})
                payload.pop('understanding_reassessment', None)
                event.event_data = payload
            await db.flush()
            replay = await get_coach_nudge_replay(db, self.uid, n['id'])
            self.assertEqual(replay['understanding']['reassessments'], [])
            self.assertTrue(replay['understanding']['outcome_known'])


    async def test_late_completion_replay_survives_more_than_500_unrelated_events(self):
        async with self.factory() as db:
            _, n, _ = await self.seed(db)
            await start_coach_action_attempt(db, self.uid, n['id'])
            db.add_all([LearningEvent(user_id=self.uid, event_type='note.updated', source='test',
                                     event_data={}, timestamp=utc_now_db()) for _ in range(520)])
            await db.flush()
            await record_coach_feedback(db, self.uid, n['id'], 'completed')
            replay = await get_coach_nudge_replay(db, self.uid, n['id'])
            self.assertTrue(replay['understanding']['outcome_known'])
            self.assertEqual(len(replay['understanding']['reassessments']), 1)
            self.assertTrue(all(e['event_type'] != 'note.updated' for e in replay['timeline']))
            ids = [e['id'] for e in replay['timeline']]
            self.assertEqual(ids, sorted(ids))
