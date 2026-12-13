"""Content-driven learning: exercise extraction, help provenance, adaptation and recovery."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_first_party_outcome_loop import (  # noqa: F401
    BASE, bank, isolated_database_url, migrated_database, migrated_database_url,
    question_ref, site, submission,
)

from app.models.chat import ChatConversation
from app.models.goal import Goal, Task
from app.models.material import Material
from app.models.learning_event import LearningEvent
from app.services import practice_coaching
from app.services.background_runner import chat_turn_enrichment_runner
from app.services.chat_question_sets import (
    QuestionItemBinding, QuestionPromptV2, QuestionSetItemSubmission, SubmitQuestionSetRequest,
    blocks_for_messages, create_submittable_question_set, submit_question_set_answers,
)
from app.services.learning_intent import parse_turn_intent
from app.services.today_primary_action_service import resolve_today_primary_action
from app.services.textbook_exercises import parse_exercises
from app.utils.utc import utc_now_db


TEXT = '''# 输入转换
1. 阅读示例。
2. 找出输入条件。
## 课后习题
1. 为什么 int("abc") 会失败？
答案：内容不是整数。
2、请比较字符串和整数。
3. 将输入改为列表，异常类型会变化吗？
A. 会
B. 不会
## 参考答案
1. 这里不再是问题？
'''


def test_book_exercises_separate_answer_keys_and_numbered_prose():
    items = parse_exercises(TEXT)
    assert len(items) == 3 and items[0].line == 5
    assert items[0].reference == '内容不是整数。'
    assert '答案' not in items[0].prompt and items[2].prompt.endswith('B. 不会')
    assert not parse_exercises('目录\n1. 什么是向量？\n2. 课后习题 ...... 42')
    assert parse_exercises('Exercises\n1. Explain the cause.\nAnswers\n1. Never show this.')[0].prompt == 'Explain the cause.'


def test_explicit_practice_and_repeated_errors_are_not_just_time_or_one_slip():
    assert parse_turn_intent('我只有五分钟，教我除法，出一道题让我试试。').requests_practice
    assert not parse_turn_intent('我只有五分钟，别考我').requests_practice
    assert not parse_turn_intent('翻译“考考我”').requests_practice
    move = practice_coaching.practice_move
    assert move([False]) == 'contrast'
    assert move([False, True, False, True, False]) == 'prerequisite'
    assert move([True, False, False]) == 'vary'
    assert move([True, True]) == 'transfer'
    assert move([True, True, True]) == 'bridge'


@pytest.mark.asyncio
async def test_rendered_bank_question_without_attestation_and_real_next_step(site, bank):
    q = (await site.questions(bank))[bank.initial_id]
    display = str(uuid4())
    shown = await site.request('POST', f'{BASE}/tasks/{bank.task_id}/exposures',
                               json={'display_id': display, 'question_ref': question_ref(q)})
    assert shown.status_code == 200
    body = {**submission(q, answer='B', hints='observed'), 'display_id': display}
    receipt = (await site.submit(bank, body)).json()
    assert receipt['passed'] and receipt['hint_exposure'] == 'none'
    assert (await site.submit(bank, body)).json()['evaluation_id'] == receipt['evaluation_id']
    resume = (await site.request('GET', '/api/today/primary-action')).json()['primary_action']
    assert resume['route'] == f"/practice/{bank.task_id}?after_attempt={receipt['evaluation_id']}"
    data = (await site.request('GET', f'{BASE}/tasks/{bank.task_id}/questions')).json()
    assert data['followup']['question_id'] == bank.alternate_id
    assert data['followup']['move'] == 'vary'
    async with site.sessions.begin() as db:
        tomorrow = await resolve_today_primary_action(db, 1, now=utc_now_db() + timedelta(days=1))
        assert tomorrow['primary_action']['route'] == resume['route']
        assert '先不看原文' in tomorrow['primary_action']['handoff']
        event = await db.get(LearningEvent, shown.json()['event_id'])
        event.event_data = {**event.event_data, 'solution_exposed': True}
        from app.services.transfer_verification_service import observed_practice_help
        assert await observed_practice_help(db, 1, bank.task_id, question_ref(q), display) == 'unknown'
        assert await observed_practice_help(db, 1, bank.task_id, question_ref(q), None) == 'unknown'
        event.event_data = {**event.event_data, 'solution_exposed': False, 'hint_exposure': 'light'}
        await db.flush()
        assert await observed_practice_help(db, 1, bank.task_id, question_ref(q), display) == 'unknown'
        event.event_data = {**event.event_data, 'hint_exposure': 'heavy'}
        await db.flush()
        assert await observed_practice_help(db, 1, bank.task_id, question_ref(q), display) == 'assisted'


@pytest.mark.asyncio
async def test_textbook_short_practice_ai_feedback_no_formal_score_and_edit_fence(site, monkeypatch):
    async with site.sessions.begin() as db:
        material = Material(user_id=1, title='Python', content=TEXT, file_type='md')
        db.add(material)
        await db.flush()
        goal = Goal(user_id=1, material_id=material.id, title='处理输入')
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title='理解 int 的输入要求')
        db.add(task)
        await db.flush()
    endpoint = f'{BASE}/tasks/{task.id}/questions'
    data = (await site.request('GET', endpoint)).json()
    assert '内容不是整数' not in str(data['exercise'])
    assert data['exercise']['question_text'] == '为什么 int("abc") 会失败？'
    q = data['exercise']
    reviewed = []
    release = asyncio.Event()

    async def review(db, uid, **kw):
        reviewed.append(kw)
        await release.wait()
        return {'feedback': '字符串可以传入，关键是内容能否转成整数。', 'move': 'vary'}

    monkeypatch.setattr(practice_coaching, 'review_answer', review)
    body = {'attempt_id': str(uuid4()), 'answer_text': 'abc 不是一个数字', 'hint_exposure': 'observed',
            'exercise_ref': {'index': q['index'], 'revision': q['revision']}}
    task_bank = SimpleNamespace(task_id=task.id)
    response = await site.submit(task_bank, body)
    assert response.status_code == 200, response.text
    assert response.json()['coaching_pending'] and response.json()['coaching_feedback']
    release.set()
    await chat_turn_enrichment_runner.drain(timeout=5)
    data = (await site.request('GET', endpoint)).json()
    assert data['latest_attempt']['score'] is None and data['latest_attempt']['remediation'] is None
    assert data['latest_attempt']['coaching_feedback'].startswith('字符串可以')
    assert data['followup']['move'] == 'vary' and '比较' in data['exercise']['question_text']
    assert len(reviewed) == 1 and '内容不是整数' in reviewed[0]['reference']
    assert (await site.submit(task_bank, body)).json()['evaluation_id'] == response.json()['evaluation_id']
    async with site.sessions() as db:
        context = await practice_coaching.task_continuation(db, 1, task.id)
        assert '字符串可以' in context and '改变一个关键条件' in context
    second = {k: data['exercise'][k] for k in ('index', 'previous_id', 'revision')}
    res = await site.submit(task_bank, {**body, 'attempt_id': str(uuid4()), 'exercise_ref': second,
                                        'answer_text': '字符串是字符序列，整数表示数值。'})
    assert res.status_code == 200 and res.json()['evaluation_id'] != response.json()['evaluation_id']
    await chat_turn_enrichment_runner.drain(timeout=5)
    assert '内容不是整数' not in reviewed[-1]['reference']
    async with site.sessions.begin() as db:
        (await db.get(Material, material.id)).content = '内容已更换'
    stale = await site.submit(task_bank, {**body, 'attempt_id': str(uuid4())})
    assert stale.status_code == 409
    assert (await site.request('GET', endpoint, user_id=2)).status_code == 404


@pytest.mark.asyncio
async def test_card_feedback_reaches_next_turn_and_respects_revocation(site):
    async with site.sessions.begin() as db:
        conv = ChatConversation(user_id=1, title='对比练习')
        db.add(conv)
        await db.flush()
        created = await create_submittable_question_set(db, 1, conv.id, title='对比练习', questions=[
            QuestionPromptV2(id=1, text='为什么需要索引？', binding=QuestionItemBinding(kind='free_ai'))])
    request = SubmitQuestionSetRequest(conversation_id=conv.id, message_id=created['message_id'],
        block_id=created['block_id'], version=2, items=[QuestionSetItemSubmission(
            question_id=1, attempt_id=str(uuid4()), answer_text='减少需要扫描的行数')])

    def review(context):
        context['teaching_move'] = 'transfer'
        return '说出了减少扫描的作用，注意索引也有维护代价。'

    async with site.sessions() as db:
        result = await submit_question_set_answers(db, 1, request, feedback_generator=review)
        prompt = await practice_coaching.classroom_continuation(db, 1, conv.id)
        assert '减少需要扫描' in prompt and '维护代价' in prompt and '不同的实际场景' in prompt
        assert not await practice_coaching.classroom_continuation(db, 2, conv.id)
        mid = created['message_id']
        blocks = await blocks_for_messages(db, 1, conv.id, [mid], with_practice=True)
        [restored] = blocks[mid][0]['saved_practice']
        assert restored['answer'] == '减少需要扫描的行数' and '维护代价' in restored['feedback_text']
        assert 'saved_practice' not in (await blocks_for_messages(db, 1, conv.id, [mid]))[mid][0]
        event = await db.get(LearningEvent, result['results'][0]['learning_event_id'])
        event.event_data = {**event.event_data, 'revoked': True}
        await db.commit()
        assert not await practice_coaching.classroom_continuation(db, 1, conv.id)
        blocks = await blocks_for_messages(db, 1, conv.id, [mid], with_practice=True)
        assert 'saved_practice' not in blocks[mid][0]
