"""PC-07: source-bound answers and learner-authored reasons are different facts."""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

import test_g2_open_evidence_f8 as g2
from test_cross_model_question_delivery import replay  # noqa: F401
from app.routers import chat
from app.models.chat import ChatMessage
from app.models.learning_event import LearningEvent
from app.models.material import Chapter
from app.services.coach_answer_feedback import record_coach_practice_result
from app.services.coach_session_state import publish_session_state, session_state_short_view
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher
from app.services.tool_registry import SESSION_STATE_TOOLS
from app.services.practice_coaching import local_coaching


@pytest_asyncio.fixture
async def textbook():
    case = g2.G2OpenEvidenceF8Tests()
    await case.asyncSetUp()
    try:
        yield case
    finally:
        await case.asyncTearDown()


async def answer(db, t, question, message, reference, *, prompt=None, excerpt=None):
    chapter = await db.get(Chapter, t.chapter_id)
    chapter.content = f'本题结论是{reference}。这里应当另行核对理由。'
    tid = await t._add_practice_turn(db, conv_id=t.conv_id, prompt=prompt or question, answer=message)
    return await record_coach_practice_result(db, t.uid, t.conv_id, tid, dict(
        question=question, user_answer=excerpt or message, concept_id=t.concept_id, chapter_id=t.chapter_id,
        verdict='correct', confidence='high', reference_answer=reference, reference_quote=chapter.content,
        facets=[dict(facet='mechanism', verdict='covered', attributed_to='learner',
                     evidence_quote=excerpt or message, hint_exposure='none')], hint_exposure='none'))


@pytest.mark.asyncio
async def test_answers_are_bound_to_a_pending_question_without_granting_an_explanation(textbook):
    t = textbook
    async with t.sessions() as db:
        for question, reply, excerpt, reference in [
            ('代回原式会出现什么情况？', '分母为零', '分母为零', '分母为零'),
            ('代回原式会出现什么情况？', '分母等于零', '分母等于零', '分母为零'),
            ('代回原式会出现什么情况？', '分母为零，对吗？', '分母为零', '分母为零'),
            ('把被排除的那个数代回原式，会发生什么？', '分母等于零，对吧？', '分母等于零', '分母为零'),
            ('这个式子需要什么条件？', 'x ≠ 0。那负数呢？', 'x ≠ 0', 'x ≠ 0'),
            ('What is the running time?', 'O(n), right?', 'O(n)', 'O(n)'),
            ('温度变化了多少？', '升高三度，为什么会这样？', '升高三度', '升高三度'),
        ]:
            record = await answer(db, t, question, reply, reference)
            assert record['recorded'], reply
            data = (await db.get(LearningEvent, record['event_id'])).event_data
            assert data['user_answer'] == excerpt
            assert data['has_follow_up'] == (reply != excerpt)
            assert data['conclusion_status'] == 'matches_reference'
            assert not data['facets'] and not data['is_independent']
            assert not record['durable_diagnostic_allowed'] and not record['covered_points']
        await t._assert_no_l2_or_fsrs_writes(db)


@pytest.mark.asyncio
async def test_no_answer_from_a_question_self_report_or_answered_example(textbook):
    t = textbook
    question = '它会改变输入吗？'
    async with t.sessions() as db:
        for msg, span, prompt in [
            ('为什么它不会改变输入？', '它不会改变输入', question),
            ('它不会改变输入吗？', '它不会改变输入', question),
            ('我现在已经完全明白了。', None, question),
            ('你刚才说它不会改变输入。', '它不会改变输入', question),
            ('这题我根本不会做。', None, question),
            ('它不会改变输入。', None, '示例：它会改变输入吗？不会，因为返回的是副本。'),
            ('它不会改变输入。', None, '练习已结束。它会改变输入吗？不会。'),
            ('需要提示吗？', None, question),
        ]:
            assert not (await answer(db, t, question, msg, '不变', prompt=prompt, excerpt=span))['recorded']
        assert not (await db.scalars(select(LearningEvent))).all()
        result = await answer(db, t, question, '返回的是副本，所以原来的输入不变。', '不变',
                              prompt='提示：返回的是副本，所以原来的输入不变。' + question)
        assert not result['durable_diagnostic_allowed'] and not result['facets']
        assert result['hint_exposure'] != 'none'
        result = await answer(db, t, question, '我选B，对不对？', 'B')
        assert result['recorded'] and result['answer_kind'] == 'selection'
        assert not result['facets'] and not result['durable_diagnostic_allowed']
        followup = '它不会改变输入，为什么切片会返回副本？'
        assert not (await answer(db, t, question, followup, '不变', excerpt='切片会返回副本'))['recorded']
        assert not (await answer(db, t, question, '我不认为它不会改变输入', '不变', excerpt='认为它不会改变输入'))['recorded']
        await t._assert_no_l2_or_fsrs_writes(db)


def test_negative_predicate_is_not_a_request_for_rescue():
    assert '先找出' not in local_coaching('切片是否改变输入？', '它不会改变原列表')
    assert '先找出' not in local_coaching('代码会继续吗？', '不会，因为异常中断了执行。')
    assert '先找出' in local_coaching('怎么证明？', '我不会做这题。')


@pytest.mark.asyncio
async def test_native_answer_and_followup_reach_feedback_tool_and_persisted_reply(replay, monkeypatch):
    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=True, auto_retrieve=False, source='test', attempts=1)))
    question = '提示：把排除的值代回原式，分母会发生什么变化？'
    reply = '✅ 正确。分母会变为零。这个判断只涉及原式，还需要区分化简式的定义域。'
    msg = '分母为零，对吗？'
    async with replay.sessions.begin() as db:
        db.add_all([ChatMessage(conversation_id=replay.conversation_id, role='user', content='给我提示'),
                    ChatMessage(conversation_id=replay.conversation_id, role='assistant', content=question)])
    calls = []
    async def create(**body):
        calls.append(body)
        tool = dict(name='record_practice_result', arguments=json.dumps(dict(
            question=question, user_answer=msg, verdict='correct', hint_exposure='none')))
        async def frames():
            first = len(calls) == 1
            delta = ({'tool_calls': [{'index': 0, 'type': 'function', 'id': 'grade1', 'function': tool}]}
                     if first else {'content': reply})
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if first else 'stop'}]}
        return frames()
    provider.client.chat.completions.create = create
    tid = str(uuid4())
    request = dict(message=msg, chat_mode='coach', conversation_id=replay.conversation_id,
                   history=[], web_search_enabled=False, turn_id=tid)
    for _ in range(2):
        response = await replay.client.post('/api/chat/send', json=request)
        assert response.status_code == 200 and '[DONE]' in response.text, response.text
    assert len(calls) == 2
    assert 'record_practice_result' in {t['function']['name'] for t in calls[0]['tools']}
    assert question in str(calls[0]['messages']) and msg in str(calls[0]['messages'])
    async with replay.sessions() as db:
        saved = await db.scalar(select(ChatMessage).where(ChatMessage.role == 'assistant', ChatMessage.turn_id == tid))
        assert saved.content == reply
        attempt, = (await db.scalars(select(LearningEvent).where(LearningEvent.event_type == 'practice.answered'))).all()
        assert attempt.event_data['user_answer'] == '分母为零' and attempt.event_data['hint_exposure'] == 'light'
        assert attempt.event_data['has_follow_up'] and not attempt.event_data['is_independent']
        receipt = await db.scalar(select(LearningEvent.event_data).where(
            LearningEvent.event_type == 'teaching.execution.receipt', LearningEvent.session_id == tid))
        assert receipt['feedback_message_id'] == saved.id and receipt['attempt_event_id'] == attempt.id


@pytest.mark.asyncio
async def test_disputed_feedback_retracts_only_the_inference_across_windows(textbook, monkeypatch):
    t = textbook
    monkeypatch.setattr('app.database.async_session_maker', t.sessions)
    async with t.sessions.begin() as db:
        prompt = '请解释点积的计算方法。'
        text = '我把两个向量的坐标直接拼起来，变成了更长的向量。'
        tid = await t._add_practice_turn(db, conv_id=t.conv_id, prompt=prompt, answer=text)
        record = await record_coach_practice_result(db, t.uid, t.conv_id, tid, dict(
            question=prompt, user_answer=text, verdict='wrong', confidence='high', concept_id=t.concept_id,
            chapter_id=t.chapter_id, reference_answer='对应分量相乘再求和', reference_quote='点积是对应分量相乘再求和'))
        db.add(ChatMessage(conversation_id=t.conv_id, role='assistant', turn_id=tid, content='❌ 不正确。'))
        await db.flush()
        state = await publish_session_state(db, t.uid, t.conv_id, tid, completed=True)
        assert '教练讲评判错' in session_state_short_view(state)
        correction = '不是我的判断，这是我转述的说法。'
        change_tid = await t._add_practice_turn(db, conv_id=t.conv_id, answer=correction)
        db.add(ChatMessage(conversation_id=t.conv_id, role='assistant', turn_id=change_tid, content='明白了。'))

    tool = build_coach_tool_dispatcher(user_id=t.uid, conversation_id=t.conv_id, turn_id=change_tid,
        selected_skill=None, search_settings=None, search_allowed=False, enabled_tools=SESSION_STATE_TOOLS,
        session_state_revision=state['revision'])
    result = await tool('update_session_state', {'changes': [dict(op='revise', status='disputed',
        item_id=f"attempt:{record['event_id']}", evidence=[{'ref': 'current_user', 'quote': correction}])]},
        call_id='correction')
    assert result['status'] == 'staged'
    async with t.sessions.begin() as db:
        state = await publish_session_state(db, t.uid, t.conv_id, change_tid, completed=True)
        assert '旧判断停用' in session_state_short_view(state)
    async with t.sessions() as db:
        original = (await db.get(LearningEvent, record['event_id'])).event_data
        assert original['user_answer'] == text and original['verdict'] == 'wrong' and not original['revoked']
        move = await g2.teaching_move(db, t.uid, goal_id=t.goal_id, task_id=None, topic='点积',
                                      adjustment=None, now=g2.utc_now_db())
        assert 'basis_event_id' not in move
        await t._assert_no_l2_or_fsrs_writes(db)
