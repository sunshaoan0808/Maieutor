"""B1–3: authenticated ASGI traces, never a browser or a live provider."""
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import URL, select
from test_external_connector_migration import _engine
from test_first_party_outcome_loop import (  # noqa: F401
    BASE, bank, clock, configure_policy, finish_remediation, objective_facts,
    question_ref, read_retest, seed_bank, site, submission, verified_failure,
)

from app.database import Base
from app.models.goal import Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.services import chapter_quiz_service as quiz
from app.services import learning_focus_service, transfer_verification_service
from app.services.learner_model_service import counts_as_ability

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def migrated_database(tmp_path):
    # The shared site needs an engine; never accept an external database URL.
    async with _engine(URL.create('sqlite+aiosqlite', database=str(tmp_path / 'trace.db'))) as engine:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield engine


@pytest.fixture(autouse=True)
def align_dates(clock, monkeypatch):
    for module in (learning_focus_service, transfer_verification_service):
        monkeypatch.setattr(module, 'utc_now_db', clock.now)


async def today(site, bank):
    response = await site.request('GET', '/api/today/primary-action', params={'goal_id': bank.goal_id})
    assert response.status_code == 200, response.text
    return response.json()['primary_action']['meta']


async def display(site, bank, question, **kwargs):
    key = str(uuid4())
    response = await site.request('POST', f'{BASE}/tasks/{bank.task_id}/exposures', json={
        'display_id': key, 'question_ref': question_ref(question), **kwargs,
    })
    assert response.status_code == 200, response.text
    return key


@pytest.mark.parametrize('mistake', [False, True], ids=['full-marks', 'one-wrong'])
async def test_quiz_is_not_a_task_attempt(site, bank, monkeypatch, mistake):
    async with site.sessions.begin() as db:
        chapter = await db.get(Chapter, bank.chapter_id)
        chapter.content = 'Python int conversion: incompatible types raise TypeError, bad values raise ValueError.'
    questions = [{'index': i, 'question': f'Conversion {i}', 'reference_answer': 'TypeError',
                  'concept_id': bank.concept_id} for i in range(3)]
    items = [{'index': i, 'score': 100, 'verdict': 'correct', 'explanation': 'Matches.'} for i in range(3)]
    if mistake:
        items[0].update(verdict='wrong', score=0, explanation='Check the type.')
    provider = SimpleNamespace(model='fixture', aclose=AsyncMock(), chat=AsyncMock(side_effect=[
        json.dumps({'questions': questions}), json.dumps({'feedback': 'Correct.', 'items': items}),
    ]))
    monkeypatch.setattr(quiz, '_background_session_factory', site.sessions)
    monkeypatch.setattr(quiz.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    start = await site.request('POST', f'/api/quiz/chapters/{bank.chapter_id}/start',
                               json={'attempt_id': str(uuid4())})
    await quiz.wait_generation_background_tasks()
    assert start.status_code == 202, start.text
    url = f"/api/quiz/attempts/{start.json()['id']}"
    assert (await site.request('GET', url, user_id=2)).status_code == 404
    assert (await site.request('GET', url)).json()['status'] == 'ready'
    body = {'answers': {str(i): 'TypeError' for i in range(3)}}
    response = await site.request('POST', url + '/submit', json=body)
    assert response.status_code == 200, response.text
    result = response.json()['result']
    assert (result['verification'], result['hint_exposure']) == ('unverified', 'unknown')
    assert result['score'] < 100 if mistake else result['score'] == 100
    async with site.sessions() as db:
        event = (await db.scalars(select(LearningEvent).where(LearningEvent.event_type == 'practice.answered'))).one()
        assert (event.user_id, event.chapter_id, event.source) == (1, bank.chapter_id, 'chapter_quiz')
        wrong = (await db.scalars(select(WrongQuestion))).one_or_none()
        review = (await db.scalars(select(ReviewSchedule))).one_or_none()
        if mistake:
            assert (wrong.user_id, wrong.concept_id) == (1, bank.concept_id)
            assert (review.user_id, review.item_type, review.item_id, review.status) == (1, 'question', wrong.id, 'pending')
        else:
            assert wrong is review is None
        assert await db.scalar(select(OutputEvaluation.id)) is None
        assert await db.scalar(select(OutcomeRetest.id)) is None
    assert await objective_facts(site, bank) == ([], None)


async def test_observed_pass_and_replay(site, bank):
    await configure_policy(site, bank, auto_schedule=True)
    q = (await site.questions(bank))[bank.initial_id]
    body = dict(submission(q, answer='B', hints='observed'), display_id=await display(site, bank, q))
    response = await site.submit(bank, body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data['score'], data['passed'], data['hint_exposure'], data['remediation']) == (100, True, 'none', None)
    assert (await site.submit(bank, body)).json() == data
    assert (await site.submit(bank, dict(body, answer_text='A'))).status_code == 409
    assert (await site.remediate(data['evaluation_id']))['reason'] == 'assessment_passed'
    async with site.sessions() as db:
        row = (await db.scalars(select(OutputEvaluation))).one()
        assert (row.user_id, row.task_id, row.chapter_id, row.material_id) == (1, bank.task_id, bank.chapter_id, bank.material_id)
        assert (await db.get(Task, row.task_id)).goal_id == bank.goal_id
        assert row.source_ref['question_id'] == bank.initial_id
        assert await db.scalar(select(OutcomeRetest.id)) is None
    facts, state = await objective_facts(site, bank)
    assert len(facts) == state.correct_count == state.attempt_count == 1
    assert counts_as_ability(facts[0]) and facts[0].source_event_id == data['source_event_id']


async def test_late_repair_today_variant_and_ownership(site, bank, clock):
    other = await seed_bank(site, user_id=2)
    assert other.initial_id in await site.questions(other, user_id=2)
    original = await verified_failure(site, bank)
    eid = original['evaluation_id']
    assert original['remediation'] is None
    plan = await site.remediate(eid)
    retest = plan['retest']
    rid = retest['id']
    assert len(plan['created']) == 1 and (await site.remediate(eid))['created'] == []
    assert retest['question_id'] == bank.alternate_id != bank.initial_id
    assert retest['question_text'] != original['source_ref']['question_text']
    assert retest['source_ref']['revision'] != original['source_ref']['revision']
    url = f'{BASE}/retests/{rid}/answer'
    body = {'answer_text': 'TypeError', 'without_hints': True}
    for method, route, payload in [
        ('GET', f'{BASE}/tasks/{bank.task_id}/questions', None),
        ('POST', f'{BASE}/tasks/{bank.task_id}/attempts', submission()),
        ('GET', f'{BASE}/attempts/{eid}', None),
        ('POST', f'{BASE}/evaluations/{eid}/remediate', {}),
        ('POST', url, body), ('POST', f'{BASE}/retests/{rid}/skip', {}),
    ]:
        denied = await site.request(method, route, user_id=2, json=payload)
        assert denied.status_code == 404, (route, denied.text)
    assert (await site.request('GET', f'{BASE}/retests', user_id=2)).json()['retests'] == []
    clock.day = date.fromisoformat(retest['due_date']) + timedelta(days=1)
    assert (await today(site, bank))['reason_code'] == 'complete_remediation'
    assert (await site.request('POST', url, json=body)).status_code == 409
    await finish_remediation(site, plan)
    ready = (await read_retest(site, rid))['readiness']
    assert ready['effective_due_date'] == (clock.day + timedelta(days=2)).isoformat()
    clock.advance(1)
    assert (await today(site, bank))['reason_code'] != 'take_retest'
    assert (await site.request('POST', url, json=body)).status_code == 409
    clock.advance(1)
    action = await today(site, bank)
    assert (action['reason_code'], action['retest_id']) == ('take_retest', rid)
    key = await display(site, bank, retest['source_ref'], retest_id=rid)
    answer = {'answer_text': 'TypeError', 'display_id': key}
    result = await site.request('POST', url, json=answer)
    assert result.status_code == 200, result.text
    assert result.json()['mastery_status'] == 'goal_assessment_verified'
    assert (await site.request('POST', url, json=answer)).json() == result.json()
    assert (await site.request('POST', url, json=dict(answer, answer_text='ValueError'))).status_code == 409
    for _ in range(2):
        assert (await today(site, bank)).get('retest_id') != rid
    assert (await read_retest(site, rid))['status'] == 'passed'
    facts, state = await objective_facts(site, bank)
    assert (state.attempt_count, state.correct_count) == (2, 1)
    assert [(f.source_type, f.source_id, f.score) for f in facts] == [
        ('output_evaluation', str(eid), 0), ('outcome_retest', str(rid), 1)]
    async with site.sessions() as db:
        row = (await db.scalars(select(OutcomeRetest))).one()
        assert (row.user_id, row.goal_id, row.task_id, row.evaluation_id) == (1, bank.goal_id, bank.task_id, eid)
        assert row.source_ref['concept_ids'] == [bank.concept_id]
        assert [f.source_event_id for f in facts] == [original['source_event_id'], row.source_ref['source_event_id']]
        assert (await db.get(Task, bank.task_id)).status == 'in_progress'


async def test_missing_variant_and_import(site, bank, clock):
    async with site.sessions.begin() as db:
        await db.delete(await db.get(Question, bank.alternate_id))
    original = await verified_failure(site, bank)
    plan = await site.remediate(original['evaluation_id'])
    retest = plan['retest']
    assert (retest['status'], retest['question_id'], retest['mastery_status']) == ('needs_question', None, 'source_required')
    assert (await today(site, bank))['reason_code'] == 'complete_remediation'
    await finish_remediation(site, plan)
    assert (await today(site, bank))['reason_code'] != 'select_retest_question'
    clock.day = date.fromisoformat(retest['due_date'])
    missing = await read_retest(site, retest['id'])
    assert missing['readiness']['ready'] and 'suggested_question' not in missing
    assert missing['missing_concepts'] == ['Python conversion']
    response = await site.request('GET', '/api/today/primary-action', params={'goal_id': bank.goal_id})
    assert response.status_code == 200, response.text
    action = response.json()['primary_action']
    meta = action['meta']
    assert meta['reason_code'] == meta['action_kind'] == 'select_retest_question'
    assert (meta['task_id'], meta['retest_id']) == (bank.task_id, retest['id'])
    assert action['route'] == f"/practice/{bank.task_id}?evaluation={original['evaluation_id']}"
    url = f"{BASE}/retests/{retest['id']}/answer"
    answer = {'answer_text': 'TypeError', 'without_hints': True}
    assert (await site.request('POST', url, json=answer)).status_code == 422
    task = f'{BASE}/tasks/{bank.task_id}'
    mismatch = await site.request('POST', task + '/question-bank', json={
        'csv_text': '题目,参考答案,知识点\nValueError 属于哪类错误？,异常处理,Python 异常处理'})
    assert mismatch.status_code == 200, mismatch.text
    still = await read_retest(site, retest['id'])
    assert 'suggested_question' not in still and still['missing_concepts'] == ['Python conversion']
    imported = await site.request('POST', task + '/question-bank', json={
        'csv_text': '题目,参考答案,知识点\nint(None) 会引发什么异常？,TypeError,Python conversion'})
    assert imported.status_code == 200, imported.text
    view = (await site.request('GET', task + '/questions')).json()['retest']
    q = view['suggested_question']
    assert q['question_id'] == imported.json()['first_question_id'] and 'answer' not in q
    assert 'missing_concepts' not in view
    assert (await today(site, bank))['reason_code'] == 'take_retest'
    result = await site.request('POST', url, json=dict(answer, question_ref=question_ref(q)))
    assert result.json()['status'] == 'passed'
    assert (await today(site, bank)).get('retest_id') != retest['id']
    facts, state = await objective_facts(site, bank)
    assert len(facts) == state.attempt_count == 2 and state.correct_count == 1


async def test_observed_solution_then_correct_is_feedback_only(site, bank, monkeypatch):
    # Suppress only the optional external coaching job, not the help classifier.
    monkeypatch.setattr('app.routers.learning_outcomes.enqueue_coaching', lambda *args: None)
    async with site.sessions.begin() as db:
        question = await db.get(Question, bank.initial_id)
        question.explanation = 'A nonnumeric string raises ValueError.'
    first = await verified_failure(site, bank)
    q = (await site.questions(bank))[bank.initial_id]
    await display(site, bank, q, feedback_evaluation_id=first['evaluation_id'])
    body = dict(submission(q, answer='B', hints='observed'), display_id=await display(site, bank, q))
    response = await site.submit(bank, body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result['hint_exposure'], result['score'], result['passed']) == ('assisted', None, None)
    facts, state = await objective_facts(site, bank)
    assert len(facts) == state.attempt_count == 1 and state.correct_count == 0


async def test_assisted_correct_twice_is_not_independent(site, bank, clock):
    await configure_policy(site, bank, auto_schedule=True)
    q = (await site.questions(bank))[bank.initial_id]
    result = await site.submit(bank, submission(q, answer='B', hints='assisted'))
    assert result.status_code == 200, result.text
    data = result.json()
    assert (data['assessment_status'], data['score'], data['passed']) == ('awaiting_review', None, None)
    plan = data['remediation']
    await finish_remediation(site, plan)
    clock.day = date.fromisoformat(plan['retest']['due_date'])
    url = f"{BASE}/retests/{plan['retest']['id']}/answer"
    graded = await site.request('POST', url, json={'answer_text': 'TypeError', 'without_hints': False})
    assert graded.status_code == 200, graded.text
    item = graded.json()
    assert (item['status'], item['response_score'], item['evidence_quality']) == ('awaiting_review', None, 'unverified')
    assert await objective_facts(site, bank) == ([], None)
