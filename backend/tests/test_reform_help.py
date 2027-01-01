from uuid import uuid4

import pytest
from test_reform_outcome import (  # noqa: F401
    align_dates, bank, clock, migrated_database, site, verified_failure, Question,
    display, submission, objective_facts, BASE, finish_remediation, date, LearningEvent, select,
)

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize('with_display', [True, False])
async def test_explicit_denial_after_solution(site, bank, monkeypatch, with_display):
    # Suppress only the optional external coaching job, not the help classifier.
    monkeypatch.setattr('app.routers.learning_outcomes.enqueue_coaching', lambda *args: None)
    async with site.sessions.begin() as db:
        question = await db.get(Question, bank.initial_id)
        question.explanation = 'A nonnumeric string raises ValueError.'
    first = await verified_failure(site, bank)
    q = (await site.questions(bank))[bank.initial_id]
    await display(site, bank, q, feedback_evaluation_id=first['evaluation_id'])
    body = dict(submission(q, answer='B', hints='none'), display_id=await display(site, bank, q))
    if not with_display:
        body.pop('display_id')
    response = await site.submit(bank, body)
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result['hint_exposure'], result['score'], result['passed']) == ('assisted', None, None)
    facts, state = await objective_facts(site, bank)
    assert len(facts) == state.attempt_count == 1 and state.correct_count == 0


@pytest.mark.parametrize('case', ['invalid', 'light', 'legacy', 'valid'])
async def test_explicit_display_contract(site, bank, case):
    q = (await site.questions(bank))[bank.initial_id]
    key = await display(site, bank, q)
    body = submission(q, answer='B', hints='none')
    if case == 'light':
        async with site.sessions.begin() as db:
            event = (await db.scalars(select(LearningEvent).where(
                LearningEvent.dedupe_key == f'prompt:{bank.task_id}:{key}'))).one()
            event.event_data = {**event.event_data, 'hint_exposure': 'light'}
    if case != 'legacy':
        body['display_id'] = str(uuid4()) if case == 'invalid' else key
    response = await site.submit(bank, body)
    assert response.status_code == 200, response.text
    data = response.json()
    expected = ('none', 100) if case in ('legacy', 'valid') else ('unknown', None)
    assert (data['hint_exposure'], data['score']) == expected
    assert (await site.submit(bank, body)).json() == data


@pytest.mark.parametrize('case', ['invalid', 'heavy'])
async def test_explicit_retest_after_recorded_help(site, bank, clock, case):
    first = await verified_failure(site, bank)
    plan = await site.remediate(first['evaluation_id'])
    await finish_remediation(site, plan)
    item = plan['retest']
    clock.day = date.fromisoformat(item['due_date'])
    rid = item['id']
    key = await display(site, bank, item['source_ref'], retest_id=rid)
    async with site.sessions.begin() as db:
        event = (await db.scalars(select(LearningEvent).where(
            LearningEvent.dedupe_key == f'prompt:{bank.task_id}:{key}'))).one()
        if case == 'heavy':
            event.event_data = {**event.event_data, 'hint_exposure': 'heavy'}
    url = f'{BASE}/retests/{rid}/answer'
    data = {'answer_text': 'TypeError', 'without_hints': True}
    if case == 'invalid':
        data['display_id'] = str(uuid4())
    result = await site.request('POST', url, json=data)
    assert result.status_code == 200, result.text
    assert result.json()['response_score'] is None
    assert (await site.request('POST', url, json=data)).json() == result.json()
