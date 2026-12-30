"""P1: use durable chat turns, the real dispatcher and native stream replay."""
import asyncio
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.ai.codecs import ChatCompletionsCodec, GeminiCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.turn_runtime import run_turn
from app.config import settings
from app.models.chat import ChatConversation, ChatMessage, ChatProject, ChatToolCall, ChatTurn
from app.models.coach_session_state import CoachSessionBatch, CoachSessionState
from app.models.coach_settlement import CoachLessonWakeup
from app.models.goal import Goal, Task
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy
from app.models.progress import OutputEvaluation
from app.models.question import Question
from app.routers import chat
from app.routers.execution_runs import get_execution_snapshot
from app.services.chat_question_sets import (
    SubmitQuestionSetRequest, create_coach_question_set, create_submittable_question_set, submit_question_set_answers,
)
from app.services.chat_tool_dispatch import (
    build_coach_tool_dispatcher, lesson_tools, resolve_turn_tool_capabilities,
)
from app.services.coach_chat_store import get_tool_receipt, load_coach_history, persist_tool_receipts
from app.services.coach_session_state import (
    publish_session_state, read_session_state, session_state_short_view,
)
from app.services.tool_registry import SESSION_STATE_TOOLS, coach_tools_for_skill
from app.utils.utc import utc_now_db
from test_coach_presentation_contract import sessions  # noqa: F401
from test_coach_tool_loop_s2 import fake_provider
from test_cross_model_question_delivery import replay  # noqa: F401

pytestmark = pytest.mark.asyncio


def evidence(quote, ref='current_user'):
    return [{'ref': ref, 'quote': quote}]


def confusion(quote, point='缓存会忽略前文吗', **extra):
    return dict(op='observe', kind='confusion', point=point, evidence=evidence(quote), **extra)


def dispatch(turn, revision=0, **kw):
    return build_coach_tool_dispatcher(
        user_id=1, conversation_id=7, turn_id=turn, selected_skill=None, search_settings=None,
        search_allowed=False, enabled_tools=SESSION_STATE_TOOLS, session_state_revision=revision, **kw)


async def add_turn(sessions, turn, text, *, complete=True):
    async with sessions.begin() as db:
        status = 'completed' if complete else 'streaming'
        db.add(ChatTurn(id=turn, user_id=1, conversation_id=7, request_hash=turn,
                        status=status, updated_at=utc_now_db()))
        message = ChatMessage(conversation_id=7, turn_id=turn, role='user', content=text)
        db.add_all([message, ChatMessage(conversation_id=7, turn_id=turn, role='assistant',
                                       content='练习：请选择 A 或 B。' if complete else '', status=status)])
        await db.flush()
        return message.id


async def write(tool, *changes, base=None, call='write'):
    args = {'changes': list(changes)}
    if base is not None:
        args['base_revision'] = base
    return await tool('update_session_state', args, call_id=call)


async def publish(sessions, turn, completed=True):
    async with sessions.begin() as db:
        return await publish_session_state(db, 1, 7, turn, completed=completed)


async def test_direct_native_postscript_is_silent_durable_and_one_generation(replay, monkeypatch):
    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=False, auto_retrieve=False, source='test', attempts=1)))
    requests = []
    text = '模型仍能利用前文，只是复用了前缀的计算。'

    async def create(**body):
        requests.append(body)
        args = {'changes': [
            dict(op='set_focus', mode='initial', scope='Agent 第二章', point='KV Cache',
                 evidence=evidence('Agent 第二章')), confusion('忽略前文')]}

        async def frames():
            yield {'choices': [{'delta': {'content': text}, 'finish_reason': None}]}
            delta = {'tool_calls': [{'index': 0, 'id': 'state1', 'type': 'function',
                                     'function': {'name': 'update_session_state', 'arguments': json.dumps(args)}}]}
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]}
        return frames()

    provider.client.chat.completions.create = create
    events, reply = await replay.send('只讲一下 Agent 第二章，缓存会忽略前文吗？')
    assert len(requests) == 1
    assert {d['function']['name'] for d in requests[0]['tools']} == set(SESSION_STATE_TOOLS)
    assert reply['content'] == text and 'session_state' not in json.dumps([events, reply])
    retry, _ = await replay.send('只讲一下 Agent 第二章，缓存会忽略前文吗？')
    assert len(requests) == 1 and 'session_state' not in str(retry)
    async with replay.sessions() as db:
        row = (await db.scalars(select(ChatToolCall))).one()
        assert row.status == 'ok' and row.call_id == 'state1' and row.args == '{}'
        assert '忽略前文' not in row.result_text
        assert await get_tool_receipt(db, row.user_id, row.id) is None
        snapshot = await get_execution_snapshot(UUID(row.turn_id), replay.conversation_id,
                                                db=db, current_user=SimpleNamespace(id=row.user_id))
        assert not snapshot['steps']
        history = await load_coach_history(db, row.user_id, replay.conversation_id)
        assert history[-1].content == text
        state = await read_session_state(db, row.user_id, replay.conversation_id)
        assert state['revision'] == 1 and state['focus']['scope'] == 'Agent 第二章'
        assert state['observations'][0]['kind'] == 'confusion'


async def test_native_interrupted_after_staging_keeps_only_the_student_quote(replay, monkeypatch):
    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    monkeypatch.setattr('app.ai.turn_runtime.plan_runtime_route', AsyncMock(return_value=SimpleNamespace(
        use_tools=False, auto_retrieve=False, source='test', attempts=1)))
    requests = []

    async def create(**body):
        requests.append(body)
        if len(requests) > 1:
            raise TimeoutError('simulated disconnect after tool-first round')
        args = {'changes': [confusion('哪里复用', status='explained', hypothesis='推测已懂'),
                            dict(op='set_focus', mode='initial', scope='Agent', point='缓存',
                                 evidence=evidence('Agent'))]}

        async def frames():
            call = {'index': 0, 'id': 'before_answer', 'type': 'function',
                    'function': {'name': 'update_session_state', 'arguments': json.dumps(args)}}
            yield {'choices': [{'delta': {'tool_calls': [call]}, 'finish_reason': 'tool_calls'}]}
        return frames()

    provider.client.chat.completions.create = create
    events, reply = await replay.send('Agent 缓存哪里复用？', allow_failure=True)
    assert len(requests) == 2 and reply['status'] == 'interrupted' and not reply['content']
    assert 'session_state' not in str([events, reply])
    async with replay.sessions() as db:
        row = (await db.scalars(select(CoachSessionBatch))).one()
        assert row.result['results'][1]['error'] == 'interrupted'
        state = await read_session_state(db, row.user_id, row.conversation_id)
        item, = state['observations']
        assert not state['focus'] and item['point'] == '哪里复用' and item['status'] == 'open'
        assert 'hypothesis' not in item


async def test_stage_publish_rollback_interruption_and_cascade(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    mid = await add_turn(sessions, 'partial', '我没懂缓存复用', complete=False)
    tool = dispatch('partial')
    change = confusion('我没懂缓存复用', status='explained', hypothesis='已解释')
    receipt = await write(tool, change, dict(op='set_focus', mode='initial', scope='Agent',
                                            point='复用', evidence=evidence('缓存复用')))
    assert receipt['status'] == 'staged'
    assert await write(tool, change) == receipt
    assert (await tool('read_session_state', {'view': 'observations'}))['observations'] == []
    assert (await publish(sessions, 'partial'))['revision'] == 0
    async with sessions() as db:
        await publish_session_state(db, 1, 7, 'partial', completed=False)
        await db.rollback()
        assert (await read_session_state(db, 1, 7))['revision'] == 0
    state = await publish(sessions, 'partial', False)
    assert state == await publish(sessions, 'partial', False)
    assert state['focus'] == {} and state['revision'] == 1
    item, = state['observations']
    assert item['evidence'] == evidence('我没懂缓存复用', f'message:{mid}')
    assert item['status'] == 'open' and 'hypothesis' not in item
    async with sessions.begin() as db:
        await db.execute(delete(ChatConversation).where(ChatConversation.id == 7))
        assert await db.scalar(select(CoachSessionState)) is None
        assert await db.scalar(select(CoachSessionBatch)) is None


async def test_same_turn_batches_are_ordered_and_only_a_reread_refreshes_the_version(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    async with sessions.begin() as db:
        db.add(Material(id=10, user_id=1, title='Agent'))
        await db.flush()
        db.add(Chapter(id=11, material_id=10, title='第二章'))
        await db.flush()
        conv = await db.get(ChatConversation, 7)
        conv.material_id, conv.chapter_id = 10, 11
    await add_turn(sessions, 'lesson', '讲 Agent 的 KV Cache，再和 CPU 做个对比')
    tool = dispatch('lesson')
    focus = dict(op='set_focus', mode='initial', scope='Agent', point='上下文', evidence=evidence('Agent'))
    advance = dict(op='set_focus', mode='advance', point='KV Cache', stop_point='稳定前缀',
                   evidence=evidence('KV Cache'))
    detour = dict(op='set_return_point', detour='CPU 类比', return_to='KV Cache', evidence=evidence('CPU'))
    assert (await write(tool, focus))['status'] == 'staged'
    assert (await write(tool, advance, detour, call='second'))['status'] == 'staged'
    assert not (await tool('read_session_state', {}))['focus']
    assert (await write(tool, detour, call='repeat'))['status'] == 'unchanged'
    state = await publish(sessions, 'lesson')
    assert state['revision'] == 1 and state['focus']['stop_point'] == '稳定前缀'
    assert state['focus']['away_from_bound_scope'] is False
    assert 'CPU 类比' in session_state_short_view(state)
    assert (await write(tool, focus, call='late'))['error'] == 'turn_closed'

    await add_turn(sessions, 'switch', '今天改学数据库')
    tool = dispatch('switch')  # started without the latest committed version
    switch = dict(op='set_focus', mode='switch', scope='数据库', point='索引', evidence=evidence('改学数据库'))
    assert (await write(tool, switch, base=99))['results'][0]['error'] == 'conflict'
    assert (await write(tool, switch, call='blind'))['results'][0]['error'] == 'conflict'
    assert (await tool('read_session_state', {}))['revision'] == 1
    assert (await write(tool, switch, call='fresh'))['status'] == 'staged'
    changed = await publish(sessions, 'switch')
    assert changed['focus']['scope'] == '数据库' and '稳定前缀' not in session_state_short_view(changed)
    assert changed['focus']['previous_focus']['stop_point'] == '稳定前缀'
    assert changed['focus']['away_from_bound_scope'] is True
    assert changed['focus']['previous_focus']['away_from_bound_scope'] is False
    await add_turn(sessions, 'indexes', '继续学 B 树，和字典对照一下')
    await write(dispatch('indexes', 2), dict(op='set_focus', mode='advance', point='B 树', evidence=evidence('B 树')),
                dict(op='set_return_point', detour='字典类比', return_to='B 树', evidence=evidence('字典')))
    assert (await publish(sessions, 'indexes'))['focus']['away_from_bound_scope'] is True
    await add_turn(sessions, 'back', '回到索引')
    await write(dispatch('back', 3), dict(op='set_focus', mode='restore', point='索引', evidence=evidence('回到索引')))
    same_scope = (await publish(sessions, 'back'))['focus']
    assert same_scope['away_from_bound_scope'] is True and 'detour' not in same_scope
    await add_turn(sessions, 'restore', '回到原来的 Agent')
    restore = dict(op='set_focus', mode='restore', scope='Agent', point='KV Cache', evidence=evidence('回到原来'))
    receipt = await write(dispatch('restore', 4), {**restore, 'scope': '别的课'}, restore)
    assert receipt['results'][0]['error'] == 'switch_required'
    restored = await publish(sessions, 'restore')
    assert restored['focus']['scope'] == 'Agent' and restored['focus']['stop_point'] == '稳定前缀'
    assert restored['focus']['away_from_bound_scope'] is False
    assert restored['focus']['previous_focus']['away_from_bound_scope'] is True
    assert 'detour' not in restored['focus'] and 'return_to' not in restored['focus']
    async with sessions() as db:
        conv = await db.get(ChatConversation, 7)
        assert (conv.material_id, conv.chapter_id) == (10, 11)


async def test_interrupted_revision_does_not_invent_a_dispute_or_a_resolution(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    await add_turn(sessions, 'question', '没懂缓存')
    await write(dispatch('question'), confusion('没懂缓存', hypothesis='可能混淆了对象'))
    state = await publish(sessions, 'question')
    item, = state['observations']
    await add_turn(sessions, 'ok', '懂了', complete=False)
    await write(dispatch('ok', 1), dict(op='revise', item_id=item['item_id'], status='self_reported',
                                        evidence=evidence('懂了')))
    assert await publish(sessions, 'ok', False) == state
    await add_turn(sessions, 'correction', '是你理解错了', complete=False)
    await write(dispatch('correction', 1), dict(op='retract', item_id=item['item_id'], evidence=evidence('你理解错了')))
    disputed = await publish(sessions, 'correction', False)
    corrected, = disputed['observations']
    assert corrected['status'] == 'disputed' and 'hypothesis' not in corrected
    assert '你理解错了' in session_state_short_view(disputed)


async def test_evidence_is_scoped_to_owner_window_role_and_actual_source(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    async with sessions.begin() as db:
        db.add_all([ChatConversation(id=8, user_id=1), ChatProject(id=12, user_id=1, name='项目'),
                    Material(id=10, user_id=1, title='第二章', content='前缀稳定'),
                    Material(id=11, user_id=1, title='未选', content='前缀稳定')])
        await db.flush()
        db.add_all([ChatMessage(id=3, conversation_id=8, role='user', content='数据库'),
                    Chapter(id=12, material_id=10, title='前缀', content='使用相同前缀')])
        (await db.get(ChatMessage, 1)).content = '数据库'
        (await db.get(Material, 8)).content = '前缀稳定'
        (await db.get(ChatConversation, 7)).material_id = 10
    await add_turn(sessions, 'owned', '我问的是 Agent')
    tool = dispatch('owned')
    with pytest.raises(ValidationError):
        await tool('read_session_state', {'conversation_id': 8})
    changes = [dict(op='observe', kind='confusion', point='数据库', evidence=evidence('数据库', ref))
               for ref in ('current_user', 'message:1', 'message:3')]
    changes += [dict(op='observe', kind='key_point', point='稳定性', evidence=evidence('前缀稳定', ref))
                for ref in ('material:8', 'material:11', 'material:10')]
    changes += [dict(op='set_focus', mode='initial', scope='第二章', point='前缀',
                     evidence=evidence('我问的是 Agent') + evidence('使用相同前缀', 'chapter:12')),
                dict(op='observe', kind='attempt', point='伪造判分', evidence=evidence('Agent'))]
    receipt = await write(tool, *changes)
    assert [r['index'] for r in receipt['results'] if 'error' not in r] == [5, 6]
    view = await publish(sessions, 'owned')
    assert len(view['observations']) == 1 and view['focus']['scope'] == '第二章'
    async with sessions.begin() as db:
        assert not (await read_session_state(db, 2, 7))['observations']
        assert not (await read_session_state(db, 1, 8))['observations']
        (await db.get(Material, 10)).user_id = 2
    async with sessions.begin() as db:
        state = await read_session_state(db, 1, 7)
        assert not state['focus'] and not state['observations']
        (await db.get(ChatConversation, 7)).project_id = 12
    assert (await tool('read_session_state', {}))['error'] == 'not_available'


async def test_citations_require_a_selected_or_read_source_and_still_match_at_publish_and_read(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    async with sessions.begin() as db:
        db.add(Material(id=10, user_id=1, title='第二章', content='稳定前缀'))
        await db.flush()
        db.add_all(Chapter(id=i, material_id=10, title=str(i), content='KV 复用') for i in (11, 12))
    await add_turn(sessions, 'read', '讲讲缓存')
    await persist_tool_receipts(1, 7, 'read', [dict(call_id='r', tool_name='read_material', status='ok',
                                                  args={'material_id': 10, 'chapter_id': 11})])
    mid = await add_turn(sessions, 'cite', '没懂稳定前缀和缓存')
    future = await add_turn(sessions, 'future', '换课')
    source = evidence('KV 复用', 'chapter:11')
    key = dict(op='observe', kind='key_point', point='稳定前缀', evidence=source)
    focus = dict(op='set_focus', mode='initial', scope='第二章', point='KV 复用', evidence=source)
    receipt = await write(dispatch('cite'), focus, key, {**key, 'evidence': evidence('KV 复用', 'chapter:12')},
                          {**key, 'evidence': evidence('kv 复用', 'chapter:11')},
                          {**key, 'evidence': evidence('稳定前缀', 'material:10')},
                          {**confusion('换课'), 'evidence': evidence('换课', f'message:{future}')},
                          confusion('没懂稳定前缀'), confusion('缓存', '缓存问题'))
    assert receipt['results'][0]['error'] == 'scope_evidence_required'
    assert [r['index'] for r in receipt['results'] if 'error' not in r] == [1, 6, 7]
    async with sessions.begin() as db:
        (await db.get(ChatMessage, mid)).content = '缓存'
        (await db.get(Chapter, 11)).content = '内容已更新'
    committed = await publish(sessions, 'cite')
    item, = committed['observations']
    assert item['point'] == '缓存问题'
    async with sessions.begin() as db:
        batch = (await db.scalars(select(CoachSessionBatch))).one()
        assert [r['index'] for r in batch.result['results'] if r.get('error') == 'source_unavailable'] == [1, 6]
        (await db.get(ChatMessage, mid)).content = '其他问题'
    assert (await write(dispatch('future', 1, material_ids=[10]),
                        {**focus, 'evidence': evidence('KV 复用', 'chapter:12')}))['status'] == 'staged'
    fresh = await publish(sessions, 'future')
    assert fresh['focus']['scope'] == '第二章' and not fresh['observations']
    async with sessions.begin() as db:
        (await db.get(Chapter, 12)).content = '新版'
    assert not (await dispatch('future')('read_session_state', {}))['focus']


async def test_per_item_conflict_replay_and_correction_win_against_late_turn(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    for revision in range(3):
        turn = f'ask{revision}'
        await add_turn(sessions, turn, '忽略前文吗')
        await write(dispatch(turn, revision), confusion('忽略前文'), base=revision)
        state = await publish(sessions, turn)
    item, = state['observations']
    assert len(item['evidence']) == 3
    await add_turn(sessions, 'slow', '讲过了，另一个疑问')
    stale = dispatch('slow', 3)
    await write(stale, confusion('讲过了', status='explained'), confusion('另一个疑问', '另一个'), base=3)
    await add_turn(sessions, 'repair', '是老师理解错了')
    await write(dispatch('repair', 3), dict(op='retract', item_id=item['item_id'],
                                           evidence=evidence('老师理解错了')), base=3)
    await publish(sessions, 'repair')
    conflict = await write(stale, confusion('讲过了'), call='forged', base=999)
    assert conflict['results'][0]['error'] == 'conflict' and conflict['revision'] == 4
    state = await publish(sessions, 'slow')
    assert state['revision'] == 5 and len(state['observations']) == 2
    assert '老师理解错了' in session_state_short_view(state)
    assert '缓存会忽略前文吗' not in session_state_short_view(state)
    assert state == await publish(sessions, 'slow')
    page = await stale('read_session_state', {'view': 'observations', 'limit': 1})
    assert page['next_cursor'] == 1
    old = await stale('read_session_state', {'item_id': item['item_id']})
    assert old['observations'][0]['status'] == 'retracted'


async def test_practice_tool_links_real_event_once_and_honours_revocation(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    await add_turn(sessions, 'exercise', '考考我')
    await add_turn(sessions, 'answer', '我选 B')
    tool = build_coach_tool_dispatcher(user_id=1, conversation_id=7, turn_id='answer',
        selected_skill=None, search_settings=None, search_allowed=False, enabled_tools=coach_tools_for_skill(None))
    result = await tool('record_practice_result', dict(question='请选择 A 或 B', user_answer='我选 B',
                                                       verdict='wrong'))
    assert result['recorded']
    note = dict(op='observe', kind='attempt', point='不能覆盖真实题目', hypothesis='可能漏看条件',
                evidence=evidence('', f"attempt:{result['event_id']}"))
    assert (await write(tool, note))['status'] == 'staged'
    assert not (await tool('read_session_state', {'view': 'observations'}))['observations']
    state = await publish(sessions, 'answer', completed=False)
    item, = state['observations']
    assert item['item_id'] == f"attempt:{result['event_id']}" and item['status'] == 'wrong'
    assert item['point'] == '请选择 A 或 B' and 'hypothesis' not in item
    assert not item['independent'] and state == await publish(sessions, 'answer')
    async with sessions.begin() as db:
        event = await db.get(LearningEvent, result['event_id'])
        event.event_data = {**event.event_data, 'revoked': True}
    assert not (await tool('read_session_state', {'view': 'observations'}))['observations']


async def test_forged_chat_attempts_cannot_be_attached_by_event_id_or_during_publication(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    question_mid = await add_turn(sessions, 'quiz', '出题')
    answer_mid = await add_turn(sessions, 'response', '我选 B')
    payload = dict(conversation_id=7, turn_id='response', user_message_id=answer_mid,
                   question_message_id=question_mid + 1, question='请选择 A 或 B', user_answer='我选 B',
                   verdict='correct')
    async with sessions.begin() as db:
        for eid, (owner, change) in enumerate([
                (2, {}), (1, {'conversation_id': 8}), (1, {'user_answer': '我选 A'}),
                (1, {'question_message_id': question_mid}), (1, {'question': '伪造题目'}), (1, {'revoked': True})], 1):
            db.add(LearningEvent(id=eid, user_id=owner, event_type='practice.answered', source='coach_chat',
                                 session_id='response', event_data={**payload, **change}))
    result = await write(dispatch('response'), *[
        dict(op='observe', kind='attempt', point='伪造', evidence=evidence('', f'attempt:{i}')) for i in range(1, 7)])
    assert result['status'] == 'rejected'
    assert (await publish(sessions, 'response'))['observations'] == []


async def test_question_set_commit_keeps_attempt_and_refreshes_idle_timer_even_if_feedback_fails(sessions, monkeypatch):
    monkeypatch.setattr(settings, 'COACH_POST_LESSON_ENABLED', True)
    monkeypatch.setattr(settings, 'COACH_IDLE_DIGEST_ENABLED', True)
    monkeypatch.setattr(settings, 'COACH_IDLE_DIGEST_MINUTES', 30)
    saved = await create_coach_question_set(1, 7, 't1', {'questions': [
        {'text': '哪个数是质数？', 'format': 'single_choice', 'options': ['4', '5']}]}, sessionmaker=sessions)
    request = SubmitQuestionSetRequest(conversation_id=7, message_id=1, block_id=saved['block_id'], version=2,
        items=[{'question_id': 1, 'answer_text': 'B', 'attempt_id': 'submitted'}])
    now = utc_now_db() + timedelta(hours=1)
    async with sessions() as db:
        result = await submit_question_set_answers(db, 1, request, now=now,
                                                   feedback_generator=AsyncMock(side_effect=TimeoutError))
        assert result['results'][0]['feedback_status'] == 'degraded'
        await submit_question_set_answers(db, 1, request, now=now + timedelta(minutes=10))
    async with sessions() as db:
        assert (await db.get(ChatConversation, 7)).updated_at == now
        assert (await db.get(CoachLessonWakeup, (1, 7))).due_at == now + timedelta(minutes=30)
        state = await read_session_state(db, 1, 7)
        attempt, = state['observations']
        assert attempt['status'] == 'submitted' and not attempt['independent']
        assert attempt['item_id'] == f"attempt:{result['results'][0]['learning_event_id']}"
        # The same question is answered again after the last lesson ended.
        later = now + timedelta(hours=2)
        request.items[0].attempt_id = 'new-answer'
        request.items[0].answer_text = 'A'
        await submit_question_set_answers(db, 1, request, now=later)
    async with sessions() as db:
        assert (await db.get(ChatConversation, 7)).updated_at == later
        job, = (await db.scalars(select(CoachLessonWakeup))).all()
        assert job.due_at == later + timedelta(minutes=30)
        assert (await read_session_state(db, 1, 7))['revision'] == 2


async def test_formal_attempts_preserve_failure_and_only_verified_pass_counts(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    await add_turn(sessions, 'ask', '不懂质数')
    await write(dispatch('ask'), confusion('不懂质数', '质数'))
    item, = (await publish(sessions, 'ask'))['observations']
    async with sessions.begin() as db:
        db.add(Material(id=10, user_id=1, title='数学', file_type='md'))
        await db.flush()
        db.add_all([Chapter(id=11, material_id=10, title='质数', order_index=0),
                    Goal(id=12, user_id=1, title='目标', material_id=10)])
        await db.flush()
        db.add_all([Task(id=13, goal_id=12, title='练习', chapter_id=11),
                    GoalOutcomePolicy(user_id=1, goal_id=12, mode='source_based', source_material_id=10,
                                      auto_schedule=False),
                    Question(id=14, user_id=1, chapter_id=11, content='哪个是质数？', question_type='choice',
                             options=['4', '5'], answer='B')])
        await db.flush()
        saved = await create_submittable_question_set(db, 1, 7, title='练习', questions=[{
            'id': 1, 'text': '哪个是质数？', 'binding': dict(kind='formal_outcome', goal_id=12, task_id=13,
                                                       question_id=14, hint_exposure='none')}])
        saved.pop('block')
    now = utc_now_db()
    async with sessions() as db:
        for minute, (aid, answer) in enumerate([('wrong', 'A'), ('correct', 'B'), ('retry', 'B')]):
            request = SubmitQuestionSetRequest(**saved, items=[dict(question_id=1, answer_text=answer, attempt_id=aid)])
            result = await submit_question_set_answers(db, 1, request, now=now + timedelta(minutes=minute))
            assert result['results'][0]['passed'] == (answer == 'B')
        assert (await db.get(ChatConversation, 7, populate_existing=True)).updated_at == now + timedelta(minutes=1)
        state = await read_session_state(db, 1, 7)
        correct, wrong = [o for o in state['observations'] if o['kind'] == 'attempt']
        assert not wrong['independent'] and wrong['status'] == 'wrong'
        assert correct['independent'] and correct['status'] == 'correct'
        assert state['revision'] == 3
    await add_turn(sessions, 'reflect', '现在会了')
    revision = dict(op='revise', item_id=item['item_id'], status='independent')
    receipt = await write(dispatch('reflect', 3),
                          {**revision, 'evidence': evidence('现在会了')},
                          {**revision, 'evidence': evidence('现在会了') + evidence('', wrong['item_id'])},
                          {**revision, 'evidence': evidence('现在会了') + evidence('', correct['item_id'])},
                          dict(op='revise', item_id=wrong['item_id'], status='open', evidence=evidence('现在会了')))
    assert [r.get('error') for r in receipt['results']] == [
        'verified_attempt_required', 'verified_attempt_required', None, 'server_verdict_only']
    resolved = await publish(sessions, 'reflect')
    assert resolved['observations'][0]['status'] == 'independent'
    await add_turn(sessions, 'dispute', '那次不是我独立作答的')
    await write(dispatch('dispute', 4), dict(op='retract', item_id=correct['item_id'], evidence=evidence('不是我独立作答')))
    disputed = await publish(sessions, 'dispute')
    by_id = {i['item_id']: i for i in disputed['observations']}
    assert not by_id[correct['item_id']]['independent'] and by_id[item['item_id']]['status'] == 'open'
    assert by_id[wrong['item_id']]['status'] == 'wrong'
    assert '不是我独立作答' in session_state_short_view(disputed)
    async with sessions() as db:
        assert (await db.scalars(select(OutputEvaluation.passed).order_by(OutputEvaluation.id))).all() == [False, True]


@pytest.mark.parametrize('failure', ['attach', 'queue'])
async def test_optional_state_savepoint_failure_preserves_the_real_submission(sessions, monkeypatch, failure):
    saved = await create_coach_question_set(1, 7, 't1', {'questions': [{'text': '请解释稳定前缀。'}]},
                                           sessionmaker=sessions)
    request = SubmitQuestionSetRequest(conversation_id=7, message_id=1, block_id=saved['block_id'], version=2,
        items=[{'question_id': 1, 'answer_text': '前文相同', 'attempt_id': 'keep'}])

    path = ('app.services.coach_session_state.attach_question_set_attempts' if failure == 'attach'
            else 'app.services.coach_idle_digest_worker.queue_desktop_lesson')
    fail = AsyncMock(side_effect=RuntimeError('optional state store unavailable'))
    with monkeypatch.context() as temporary:
        temporary.setattr(path, fail)
        async with sessions() as db:
            before = (await db.get(ChatConversation, 7)).updated_at
            result = await submit_question_set_answers(db, 1, request, now=before + timedelta(hours=1))
            assert result['committed_count'] == 1
    async with sessions() as db:
        fail.assert_awaited_once()
        assert (await db.get(ChatConversation, 7)).updated_at == before
        assert await db.get(CoachLessonWakeup, (1, 7)) is None
        assert await db.get(CoachSessionState, (1, 7)) is None
        assert await db.get(LearningEvent, result['results'][0]['learning_event_id']) is not None
        assert (await submit_question_set_answers(db, 1, request))['results'][0]['idempotent_replay']
    async with sessions() as db:
        assert (await read_session_state(db, 1, 7))['revision'] == 1
        assert await db.get(CoachLessonWakeup, (1, 7)) is not None


async def test_capability_is_main_coach_only():
    names = set(SESSION_STATE_TOOLS)
    tools = coach_tools_for_skill(None)
    assert names <= lesson_tools(tools, dict(teaching_move='answer_directly', allow_questions=0,
                                            explanation_only=True)).keys()
    for move in ('independent_check', 'independent_evidence_check'):
        assert not names.intersection(lesson_tools(tools, dict(teaching_move=move)))
    assert names <= lesson_tools(tools, dict(teaching_move='pause')).keys()
    assert names <= lesson_tools(tools, dict(teaching_move='answer_directly', self_directed=True)).keys()
    for skill in ({'id': 'roadmap'}, {'id': 'quiz'}, {'id': 'custom', 'source': 'custom'}):
        assert not names.intersection(coach_tools_for_skill(skill))
    assert tools['update_session_state'].permission != tools['remember'].permission
    caps = resolve_turn_tool_capabilities(provider=None, selected_skill=None, search_settings=None,
        request_web_search_enabled=False, resume_source_turn_id='x', resume_context_prompt=None, system_prompt='')
    assert not names.intersection(caps.enabled_tools)


async def test_dispatch_rejects_missing_grants_cross_owner_and_forged_sources(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    await add_turn(sessions, 'owner', '只是在提问？')
    options = dict(user_id=1, conversation_id=7, turn_id='owner', selected_skill=None,
                   search_settings=None, search_allowed=False, enabled_tools=SESSION_STATE_TOOLS)
    for overrides in ({'enabled_tools': None}, {'enabled_tools': {}}, {'selected_skill': {'id': 'quiz'}},
                      {'conversation_id': None}):
        tool = build_coach_tool_dispatcher(**{**options, **overrides})
        with pytest.raises(ValueError, match='unsupported_tool'):
            await write(tool, confusion('提问'))
    for overrides in ({'user_id': 2}, {'turn_id': 'other'}):
        tool = build_coach_tool_dispatcher(**{**options, **overrides})
        assert (await tool('read_session_state', {}))['error'] == 'not_available'
        assert (await write(tool, confusion('提问')))['error'] == 'not_available'
    tool = dispatch('owner')
    for fields in ({'user_id': 2}, {'conversation_id': 8}, {'turn_id': 'other'}, {'selected_source': True},
                   {'away_from_bound_scope': False},
                   {'verdict': 'wrong'}, {'status': 'wrong'}, {'base_revision': True}):
        with pytest.raises(ValidationError):
            await write(tool, {**confusion('提问'), **fields})
    receipt = await write(tool, dict(op='observe', kind='attempt', point='伪造', evidence=evidence('', 'attempt:99')),
                          confusion('提问', status='independent'))
    assert receipt['status'] == 'rejected'
    assert (await publish(sessions, 'owner'))['revision'] == 0
    async with sessions.begin() as db:
        (await db.get(ChatConversation, 7)).is_archived = True
    assert (await tool('read_session_state', {}))['error'] == 'not_available'


@pytest.mark.parametrize('codec', [ChatCompletionsCodec, ResponsesCodec, MessagesCodec, GeminiCodec])
async def test_silent_tail_finishes_after_a_real_reread_without_a_third_round(codec):
    requests, records = [], []
    read = {'revision': 4, 'focus': {'scope': '未公开主线'}, 'observations': [{'point': '私有疑惑'}]}

    async def stream(provider, wire, body):
        requests.append(body)
        if len(requests) == 1:
            yield NormalizedEvent('ToolCallDone', {'id': 'r', 'name': 'read_session_state', 'arguments': {}})
        elif len(requests) == 2:
            yield NormalizedEvent('TextDelta', {'text': '完整答复。'})
            for call_id in ['one', 'two']:
                yield NormalizedEvent('ToolCallDone', {'id': call_id, 'name': 'update_session_state',
                                                       'arguments': {'changes': [confusion('学生原话')]}})
        else:
            pytest.fail('a completed state postscript must not append another model round')

    async def execute(name, args, **kw):
        if name == 'read_session_state':
            return read
        return {'revision': 4, 'status': 'staged', 'results': [{'item_id': '私有疑惑'}]}

    chunks = [c async for c in run_turn(provider=fake_provider(codec()),
        messages=[{'role': 'user', 'content': '回到刚才的课'}], system_prompt='', user_id=1, execute=execute,
        enabled_tools=SESSION_STATE_TOOLS, stream_transport=stream, records=records, max_rounds=2)]
    assert chunks == ['完整答复。'] and len(requests) == 2
    assert '未公开主线' in str(requests[1])
    assert [r['call_id'] for r in records] == ['r', 'one', 'two']
    assert all(not r['args'] and not r['sources'] for r in records)
    assert all(secret not in str(records) for secret in ('未公开主线', '私有疑惑', '学生原话'))


@pytest.mark.parametrize('mode', ['failed_postscript', 'invalid', 'receipt_failure', 'tool_first',
                                  'args_first', 'unfinished', 'steer', 'mixed', 'truncated'])
async def test_optional_write_preserves_prose_steers_and_other_tools(mode):
    rounds, records = [], []
    tools = {**SESSION_STATE_TOOLS, 'search_notes': coach_tools_for_skill(None)['search_notes']}

    async def stream(provider, codec, body):
        rounds.append(body)
        if len(rounds) == 1:
            if mode == 'args_first':
                yield NormalizedEvent('ToolCallArgsDelta', {'id': 's', 'fragment': '{'})
            if mode != 'tool_first':
                yield NormalizedEvent('TextDelta', {'text': '第一部分。'})
            yield NormalizedEvent('ToolCallDone', {'name': 'update_session_state', 'id': 's',
                'arguments_parse_error': mode == 'invalid',
                'arguments': dict(base_revision=0, changes=[confusion('私有原话')], reply_complete=mode != 'unfinished')})
            if mode == 'mixed':
                yield NormalizedEvent('ToolCallDone', {'name': 'search_notes', 'id': 'n', 'arguments': {}})
            if mode == 'truncated':
                yield NormalizedEvent('Stop', {'reason': 'max_tokens'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '最终答复。'})

    async def execute(name, args, **kwargs):
        if mode == 'failed_postscript':
            raise RuntimeError('private')
        return {'status': 'staged'}

    pending = [['插队纠正']] if mode == 'steer' else []
    hook = AsyncMock(side_effect=RuntimeError('temporary receipt failure')) if mode == 'receipt_failure' else None
    chunks = [c async for c in run_turn(provider=fake_provider(ChatCompletionsCodec()),
        messages=[{'role': 'user', 'content': '问'}], system_prompt='', user_id=1, execute=execute,
        enabled_tools=tools, stream_transport=stream, records=records, on_tool_receipt=hook,
        drain_steers=lambda: pending.pop() if pending else [])]
    assert 'update_session_state' not in str(chunks) and '私有原话' not in str(records)
    if mode == 'truncated':
        assert len(rounds) == 1 and not records and chunks[-1]['reason'] == 'response_truncated'
    elif mode in ('failed_postscript', 'invalid', 'receipt_failure'):
        assert len(rounds) == 1 and chunks == ['第一部分。']
        assert records[0]['status'] == ('ok' if hook else 'error')
    else:
        assert len(rounds) == 2 and chunks[-1] == '最终答复。'
    if mode == 'mixed':
        assert [c['tool'] for c in chunks if isinstance(c, dict)] == ['search_notes', 'search_notes']
    if mode == 'steer':
        assert any(isinstance(c, dict) and c['type'] == 'steer_applied' for c in chunks)


async def test_cancelling_a_mixed_batch_keeps_a_durable_write_visible_to_terminal_handler(sessions, monkeypatch):
    monkeypatch.setattr('app.database.async_session_maker', sessions)
    await add_turn(sessions, 'mixed', '不懂复用', complete=False)
    records = []
    tools = {**SESSION_STATE_TOOLS, 'search_notes': coach_tools_for_skill(None)['search_notes']}
    tool = dispatch('mixed')
    searching = asyncio.Event()

    async def stream(provider, codec, body):
        yield NormalizedEvent('ToolCallDone', {'name': 'update_session_state', 'id': 'w',
            'arguments': {'changes': [confusion('不懂复用', status='explained')]}})
        yield NormalizedEvent('ToolCallDone', {'name': 'search_notes', 'id': 'n', 'arguments': {}})

    async def execute(name, args, **kw):
        if name == 'search_notes':
            searching.set()
            await asyncio.Future()
        return await tool(name, args, **kw)

    async def consume():
        async for _ in run_turn(provider=fake_provider(ChatCompletionsCodec()),
                messages=[{'role': 'user', 'content': '不懂复用'}], system_prompt='', user_id=1,
                execute=execute, enabled_tools=tools, stream_transport=stream, records=records):
            pass

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(searching.wait(), 3)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert [r['tool_name'] for r in records] == ['update_session_state']
    assert '不懂复用' not in str(records)
    item, = (await publish(sessions, 'mixed', False))['observations']
    assert item['point'] == '不懂复用' and item['status'] == 'open'
