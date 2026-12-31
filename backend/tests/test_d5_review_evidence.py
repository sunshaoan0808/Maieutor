"""D5: chapter ratings remain observations, not invented concept mastery."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4
import httpx
from fastapi import FastAPI, HTTPException

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.main import app
from app.models.concept import Concept, ConceptLink
from app.models.goal import Goal, Task
from app.models.outcome import GoalOutcomePolicy, OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.learner_model import LearnerEvidence, UserConceptState
from app.models.learning_event import LearningEvent
from app.models.material import Material, Chapter
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.models.sync import SyncReceipt
from app.models.user import User
from app.routers.review import ReviewCompleteRequest, ReviewSubmitRequest, complete_review_task, router, submit_review_answers
from app.services.chapter_mastery_service import concepts_lit_between, get_chapter_mastery
from app.services.learning_event_service import record_learning_event
from app.services.learner_model_service import record_review_result_evidence
from app.services.projection_outbox_service import replay_projections
from app.utils.sync import begin_idempotent_operation, complete_idempotent_operation


class ChapterReviewEvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'd5.sqlite'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.now = datetime.now() - timedelta(days=1)
        async with self.sessions() as db:
            db.add_all([User(id=i, username=f"d5-{i}", email=f"d5-{i}@example.com",
                             hashed_password="hash") for i in (1, 2)])
            material = Material(user_id=1, title="D5")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="Chapter", content="Recall", mastery_level=64)
            db.add(chapter)
            await db.flush()
            concepts = []
            for i in range(3):
                concept = Concept(user_id=1 if i < 2 else 2, name=f"C{i}", name_normalized=f"c{i}")
                db.add(concept)
                await db.flush()
                concepts.append(concept.id)
                if i < 2:
                    db.add(ConceptLink(user_id=1, concept_id=concept.id, target_type="chapter",
                                       target_id=chapter.id, link_type="covers"))
            schedule = ReviewSchedule(user_id=1, item_type="chapter", item_id=chapter.id,
                                      status="pending", scheduled_date=self.now)
            db.add(schedule)
            await db.commit()
            self.chapter_id, self.task_id, self.concepts = chapter.id, schedule.id, concepts
            self.material_id = material.id

        async def isolated_db():
            async with self.sessions.begin() as db:
                yield db

        self.uid = 1
        server = FastAPI()
        server.include_router(router, prefix='/api/review')
        server.dependency_overrides[get_db] = isolated_db
        server.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url='http://test')
        self.path = f'/api/review/{self.task_id}'

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.tmp.cleanup()

    async def assert_unmapped(self, db, result):
        self.assertEqual((await db.get(Chapter, self.chapter_id)).mastery_level, 64)
        self.assertEqual(await db.scalar(select(func.count(LearnerEvidence.id))), 0)
        self.assertEqual(await db.scalar(select(func.count(UserConceptState.concept_id))), 0)
        self.assertIsNone(result["mastery_before"])
        self.assertIsNone(result["mastery_after"])
        self.assertTrue(result["chapter_mastery"]["evidence_insufficient"])

    async def test_self_rating_does_not_change_legacy_score_or_all_linked_concepts(self):
        async with self.sessions() as db:
            result = await complete_review_task(
                self.task_id, ReviewCompleteRequest(attempt_id=uuid4(), quality=5),
                db, await db.get(User, 1))
            await db.commit()
            await self.assert_unmapped(db, result)
            self.assertIsNone(result["chapter_mastery_level"])
            self.assertIsNone(result["mastery_status"])
            self.assertTrue(result["next_review_at"].endswith("Z"))

    async def bank(self):
        async with self.sessions.begin() as db:
            goal = Goal(user_id=1, material_id=self.material_id, title='题库')
            db.add(goal)
            await db.flush()
            task = Task(goal_id=goal.id, chapter_id=self.chapter_id, title='练习')
            db.add_all([task, GoalOutcomePolicy(user_id=1, goal_id=goal.id, mode='source_based',
                                               source_material_id=self.material_id)])
            await db.flush()
            attempt = OutputEvaluation(user_id=1, task_id=task.id, output_text='首次作答')
            db.add(attempt)
            await db.flush()
            db.add_all([
                Question(id=11, user_id=1, chapter_id=self.chapter_id, question_type='choice',
                         content='哪个更大？', options=['数字一', '数字二'], answer='B'),
                Question(id=12, user_id=1, chapter_id=self.chapter_id, question_type='fill_blank',
                         content='2 + 3', answer='5'),
                Question(id=13, user_id=1, chapter_id=self.chapter_id, question_type='choice',
                         content='重复选项', options=['A. 甲', 'B. 甲'], answer='A'),
                Question(id=14, user_id=1, chapter_id=self.chapter_id, question_type='fill_blank',
                         content='禁止提前泄漏的保留题', answer='保密'),
                Question(id=15, user_id=1, chapter_id=self.chapter_id, question_type='fill_blank',
                         content='撤回题', answer='撤回'),
                Question(id=16, user_id=2, chapter_id=self.chapter_id, question_type='fill_blank',
                         content='他人题', answer='他人'),
            ])
            await db.flush()
            db.add_all([WrongQuestion(user_id=1, question_id=15, retracted_at=self.now),
                        OutcomeRetest(user_id=1, goal_id=goal.id, task_id=task.id, evaluation_id=attempt.id,
                                      question_id=14, status='scheduled', mode='source_based', due_date=self.now.date())])

    async def content(self):
        response = await self.client.get(self.path + '/content')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers.get('Cache-Control'), 'no-store')
        return response.json()

    async def submit(self, content, answers, **extra):
        return await self.client.post(self.path + '/submit', json={
            'attempt_id': str(uuid4()), 'review_token': content['review_token'],
            'answers': [{'question_id': key, 'answer': value} for key, value in answers], **extra,
        })

    async def test_bank_score_is_bound_to_options_and_replays_once_without_ai_or_mastery(self):
        await self.bank()
        with patch('app.ai.factory.AIProviderFactory.create_provider', new_callable=AsyncMock) as factory:
            content = await self.content()
            self.assertEqual(content['source'], 'question_bank')
            self.assertEqual([q['id'] for q in content['questions']], [11, 12])
            self.assertNotIn('reference_answer', json.dumps(content))
            self.assertNotIn('correct_answer', json.dumps(content))
            answers = [(12, '5'), (11, '数字二')]
            attempt = str(uuid4())
            first = await self.submit(content, answers, attempt_id=attempt)
            self.assertEqual(first.status_code, 200, first.text)
            result = first.json()
            self.assertEqual(result['items'][0]['user_answer'], '数字二')
            self.assertEqual(result['items'][0]['reference_answer'], '数字二')
            self.assertEqual(result['score'], 100)
            self.assertEqual(result['quality'], 5)
            self.assertTrue(result['schedule_updated'])
            replay = await self.submit(content, answers, attempt_id=attempt)
            self.assertEqual(replay.json(), result)
            self.assertEqual(replay.headers.get('Cache-Control'), 'no-store')
            self.assertEqual((await self.submit(content, answers)).status_code, 409)
            factory.assert_not_awaited()
        async with self.sessions() as db:
            await self.assert_unmapped(db, result)
            self.assertEqual(result["verification"], "unverified")
            self.assertEqual((await db.get(ReviewSchedule, self.task_id)).repetitions, 1)
            event = (await db.scalars(select(LearningEvent).where(
                LearningEvent.event_type == "review.completed"))).one()
            self.assertEqual(event.event_data["normalized_score"], 1.0)

    async def test_only_configured_bank_keys_can_issue_a_zero_score(self):
        await self.bank()
        content = await self.content()
        answers = [(11, '数字一'), (12, '4')]
        async with self.sessions.begin() as db:
            (await db.scalar(select(GoalOutcomePolicy))).mode = 'practice'
        self.assertEqual((await self.submit(content, answers)).status_code, 409)
        provider = SimpleNamespace(chat=AsyncMock(return_value='{}'))
        with patch('app.ai.factory.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)):
            self.assertEqual((await self.content())['source'], 'self_recall')
        async with self.sessions.begin() as db:
            (await db.scalar(select(GoalOutcomePolicy))).mode = 'source_based'
        result = (await self.submit(await self.content(), answers)).json()
        self.assertEqual((result['score'], result['quality']), (0, 0))
        self.assertTrue(result['schedule_updated'])
        async with self.sessions() as db:
            task = await db.get(ReviewSchedule, self.task_id)
            self.assertEqual(task.last_quality, 0)
            self.assertNotEqual(task.scheduled_date, self.now)

    async def test_incomplete_forged_or_stale_attempt_never_mutates_schedule(self):
        await self.bank()
        content = await self.content()
        answers = [(11, '数字一'), (12, '5')]
        for invalid in ([(11, '数'), (12, '5')], answers[:1], answers + answers[:1],
                        [(11, '数字一'), (14, '5')], [(11, '数字一'), (12, '  ')]):
            self.assertEqual((await self.submit(content, invalid)).status_code, 422)
        self.assertEqual((await self.submit(content, answers, review_token=content['review_token'] + 'x')).status_code, 409)
        self.assertEqual((await self.submit(content, answers, score=100)).status_code, 422)
        self.uid = 2
        self.assertEqual((await self.submit(content, answers)).status_code, 404)
        self.uid = 1
        async with self.sessions.begin() as db:
            (await db.get(Question, 11)).answer = 'A'
        self.assertEqual((await self.submit(content, answers)).status_code, 409)
        updated = await self.content()
        async with self.sessions.begin() as db:
            (await db.get(Question, 11)).options = ['数字二', '数字一']
        self.assertEqual((await self.submit(updated, answers)).status_code, 409)
        updated = await self.content()
        async with self.sessions.begin() as db:
            (await db.scalar(select(OutcomeRetest))).question_id = 11
        self.assertEqual((await self.submit(updated, answers)).status_code, 409)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(SyncReceipt)))
            self.assertIsNone(await db.scalar(select(LearningEvent)))
            self.assertEqual((await db.get(ReviewSchedule, self.task_id)).scheduled_date, self.now)

    async def test_an_issued_review_cannot_follow_replaced_source_or_skipped_task(self):
        await self.bank()
        content = await self.content()
        answers = [(11, '数字二'), (12, '5')]
        async with self.sessions.begin() as db:
            (await db.get(Chapter, self.chapter_id)).content = '新版章节'
        self.assertEqual((await self.submit(content, answers)).status_code, 409)
        content = await self.content()
        skipped = await self.client.post(f'/api/review/tasks/{self.task_id}/skip')
        self.assertEqual(skipped.status_code, 200)
        self.assertEqual((await self.submit(content, answers)).status_code, 409)
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(LearningEvent)))
            task = await db.get(ReviewSchedule, self.task_id)
            self.assertEqual(task.status, 'skipped')
            self.assertEqual(task.scheduled_date, self.now)

    async def test_model_is_only_a_practice_source_and_self_rating_is_explicit(self):
        provider = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({
            'source': 'question_bank', 'score': 100, 'questions': [
                {'id': 8, 'question': '哪个更大？', 'type': 'choice', 'options': ['数字一', '数字二'],
                 'correct_answer': 'A', 'criterion': 'exact_answer_key_v1'},
                {'id': 8, 'question': '解释原因', 'type': 'short_answer', 'reference_answer': '建议核对位值'},
            ]})))
        with patch('app.ai.factory.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)):
            content = await self.content()
            self.assertEqual(content['source'], 'free_ai')
            self.assertEqual(content['criterion'], 'self_rating')
            self.assertEqual([q['id'] for q in content['questions']], [1, 2])
            self.assertNotIn('建议核对位值', str(content))
            result = await self.submit(content, [(1, '数字二'), (2, '我的回答')])
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['items'][0]['reference_answer'], '数字一')
            self.assertIsNone(result.json()['items'][0]['correct'])
            self.assertIsNone(result.json()['score'])
            self.assertIsNone(result.json()['quality'])
            self.assertFalse(result.json()['schedule_updated'])
            provider.chat.assert_awaited_once()
        async with self.sessions() as db:
            self.assertEqual((await db.get(ReviewSchedule, self.task_id)).scheduled_date, self.now)
            self.assertIsNone(await db.scalar(select(LearningEvent)))
        path = f'/api/review/tasks/{self.task_id}/complete'
        rating = {'attempt_id': str(uuid4()), 'quality': 4, 'expected_due_at': result.json()['expected_due_at']}
        saved = await self.client.post(path, json=rating)
        self.assertEqual(saved.json()['honest_status'], 'self_rated')
        self.assertEqual((await self.client.post(path, json=rating)).json(), saved.json())
        rating['attempt_id'] = str(uuid4())
        self.assertEqual((await self.client.post(path, json=rating)).status_code, 409)

    async def test_no_zero_question_success_on_invalid_or_unavailable_generation(self):
        for reply in (TimeoutError(), '{}', '[]', 'invalid', '{"questions":[{}]}',
                      '{"questions":[{"type":"choice","question":"q","options":["A. X","B. X"],"correct_answer":"A"}]}'):
            provider = SimpleNamespace(chat=AsyncMock(side_effect=[reply]))
            with patch('app.ai.factory.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)):
                content = await self.content()
                self.assertEqual(content['source'], 'self_recall')
                self.assertTrue(content['questions'][0]['question'])
                result = await self.submit(content, [(1, '我的回答')])
                self.assertFalse(result.json()['schedule_updated'])
                self.assertIsNone(result.json()['score'])
                provider.chat.assert_awaited_once()
        async with self.sessions() as db:
            self.assertIsNone(await db.scalar(select(LearningEvent)))
            self.assertEqual((await db.get(ReviewSchedule, self.task_id)).scheduled_date, self.now)

    async def test_blank_quiz_never_calls_the_model_or_completes_a_review(self):
        await self.bank()
        content = await self.content()
        async with self.sessions() as db:
            user = await db.get(User, 1)
            with patch("app.ai.factory.AIProviderFactory.create_provider", new_callable=AsyncMock) as factory:
                for answers in ([], [{"question_id": 11, "answer": "数字二"}, {"question_id": 12, "answer": "  "}]):
                    with self.assertRaises(HTTPException) as failure:
                        await submit_review_answers(self.task_id, ReviewSubmitRequest(
                            attempt_id=uuid4(), review_token=content['review_token'], answers=answers), db, user)
                    self.assertEqual(failure.exception.status_code, 422)
                factory.assert_not_awaited()
            self.assertIsNone(await db.scalar(select(LearningEvent)))

    async def test_legacy_request_can_only_read_its_matching_receipt(self):
        path = self.path + '/submit'
        body = {'attempt_id': str(uuid4()), 'answers': [{'question': '旧题', 'answer': 'A'}],
                'coach_action_attempt_id': None}
        historical = {'assessment_source': 'chapter_review_ai', 'score': 90, 'quality': 5}
        async with self.sessions.begin() as db:
            operation = await begin_idempotent_operation(db, user_id=1, idempotency_key=body['attempt_id'],
                method='POST', path=path, body=body)
            await complete_idempotent_operation(db, operation, historical)
        self.assertEqual((await self.client.post(path, json=body)).json(), historical)
        body['answers'][0]['answer'] = 'B'
        self.assertEqual((await self.client.post(path, json=body)).status_code, 409)
        body['attempt_id'] = str(uuid4())
        self.assertEqual((await self.client.post(path, json=body)).status_code, 422)
        async with self.sessions() as db:
            self.assertEqual((await db.get(ReviewSchedule, self.task_id)).scheduled_date, self.now)
            self.assertIsNone(await db.scalar(select(LearningEvent)))

    async def test_explicit_owned_mapping_records_only_one_concept_and_replays(self):
        async with self.sessions() as db:
            event = await record_learning_event(
                db, 1, "review.completed", source="review_router", occurred_at=self.now,
                payload={"concept_id": self.concepts[0], "quality": 4, "item_type": "chapter",
                         "used_hint": False, "answer_revealed_before_attempt": False, "user_answer": "A",
                         "item_id": self.chapter_id, "verification": "verified_correct"})
            for _ in range(2):
                count = await record_review_result_evidence(db, 1, target_type="chapter",
                    target_id=self.chapter_id, concept_id=self.concepts[0], quality=4,
                    verification="verified_correct",
                    source_event_id=event["id"], observed_at=self.now, next_review_at=None)
                self.assertEqual(count, 1)
            rejected = await record_review_result_evidence(db, 1, target_type="chapter",
                target_id=self.chapter_id, concept_id=self.concepts[2], quality=4,
                source_event_id=event["id"], observed_at=self.now, next_review_at=None)
            self.assertEqual(rejected, 0)
            await replay_projections(db, 1)
            rows = (await db.scalars(select(LearnerEvidence))).all()
            self.assertEqual([row.concept_id for row in rows], [self.concepts[0]])
            self.assertEqual(rows[0].source_event_id, event["id"])
            self.assertEqual(rows[0].score, 1)
            projection = await get_chapter_mastery(db, 1, self.chapter_id)
            self.assertEqual(projection["source_counts"]["review"], 1)
            self.assertEqual(projection["observed_concepts"], 1)

    async def test_historical_high_rating_does_not_light_concept_or_hide_first_verified_review(self):
        async with self.sessions() as db:
            cid = self.concepts[0]
            payload = {"concept_id": cid, "quality": 5, "item_type": "question", "item_id": 42}
            old = await record_learning_event(db, 1, "review.completed", source="review_router",
                                              occurred_at=self.now, payload=payload)
            db.add(LearnerEvidence(
                user_id=1, concept_id=cid, evidence_category="direct", evidence_type="review_result",
                source_type="review", source_event_id=old["id"], score=1, reliability=.9,
                model_version="explainable-rules-v1", observed_at=self.now, payload={"quality": 5},
            ))
            await db.flush()
            start = self.now + timedelta(hours=1)
            self.assertEqual(await concepts_lit_between(db, 1, self.now, start), [])
            self.assertEqual((await get_chapter_mastery(db, 1, self.chapter_id))["observed_concepts"], 0)
            await record_learning_event(db, 1, "review.completed", source="review_router",
                                        occurred_at=start, payload={**payload, "verification": "verified_incorrect",
                                        "used_hint": False, "answer_revealed_before_attempt": False, "user_answer": "B"})
            await replay_projections(db, 1)
            lit = await concepts_lit_between(db, 1, start, start + timedelta(hours=1))
            self.assertTrue(lit[0]["concepts"][0]["new"])
            projection = await get_chapter_mastery(db, 1, self.chapter_id)
            self.assertEqual(projection["source_counts"]["review"], 1)
            self.assertEqual(projection["concepts"][0]["attention"], "missed")
            self.assertEqual((await db.get(UserConceptState, (1, cid))).correct_count, 0)
