"""PC-05: exercise the chat receipt, replay, and decision boundary on isolated SQLite."""
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models.chat import ChatActionDraft, ChatConversation
from app.models.note import Note
from app.routers import chat
from app.services.coach_drafts import create_action_draft
from test_cross_model_question_delivery import TURN_ID, replay  # noqa: F401

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize('message, expected', [
    ('把刚才的结论记成一条笔记', 1),
    ('先解释定义域，再帮我记一条笔记', 1),
    ('算了，换种写法，帮我把刚才的结论记成笔记', 1),
    ('再试一次', 1),
])
async def test_native_tool_proposal_is_checked_against_current_user_words(replay, monkeypatch, message, expected):
    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        if len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'type': 'function', 'id': 'draft-1', 'function': {
                'name': 'create_note', 'arguments': json.dumps(dict(title='定义域', content='先看分母。'))}}]}
        else:
            delta = {'content': '先看分母。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send(message)
    assert calls and '先看分母' in reply['content']
    assert len(reply.get('drafts') or []) == expected
    assert sum(e.get('type') == 'draft_created' for e in events) == expected
    async with replay.sessions() as db:
        assert len((await db.scalars(select(ChatActionDraft.id))).all()) == expected
        assert await db.scalar(select(Note.id)) is None


@pytest.mark.parametrize('message', [
    '感觉可以哦 把该记忆的记忆 然后把该添加到日程的 以最小可行做动拆分做成每日todo',
    '再试一次',
])
async def test_native_daily_plan_draft_works_for_natural_planning_and_retry(replay, monkeypatch, message):
    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        declared = {
            (t.get('function') or {}).get('name') or t.get('name')
            for t in (body.get('tools') or [])
            if isinstance(t, dict)
        }
        if 'add_daily_plan_items' not in declared and len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'type': 'function', 'id': 'load-plan-1', 'function': {
                'name': 'load_tools',
                'arguments': json.dumps(dict(names=['add_daily_plan_items'])),
            }}]}
        elif not any(c.get('called_plan') for c in calls):
            calls[-1]['called_plan'] = True
            delta = {'tool_calls': [{'index': 0, 'type': 'function', 'id': 'draft-plan-1', 'function': {
                'name': 'add_daily_plan_items',
                'arguments': json.dumps(dict(date='2026-12-30', items=[dict(title='抄背常用等价无穷小')])),
            }}]}
        else:
            delta = {'content': '已为你生成待确认日程草案。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send(message)
    assert calls and '待确认日程草案' in reply['content']
    assert len(reply.get('drafts') or []) == 1
    assert sum(e.get('type') == 'draft_created' for e in events) == 1


async def test_tool_capable_model_handles_remember_semantically_without_regex_hijack(replay, monkeypatch):
    """On tool-capable models, even '记住：...' goes to the Coach AI (not pre-LLM regex hijack)."""
    from app.models.memory import UserMemory

    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        if len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'type': 'function', 'id': 'mem-1', 'function': {
                'name': 'remember',
                'arguments': json.dumps(dict(
                    key='weekly_review_slot',
                    value='我每周三晚上复盘',
                    category='preference',
                    user_explicitly_requested=True,
                )),
            }}]}
        else:
            delta = {'content': '好的，已经直接帮你记住每周三晚上复盘的习惯了！'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    events, reply = await replay.send('记住：我每周三晚上复盘')
    assert len(calls) == 2
    assert '已经直接帮你记住' in reply['content']
    assert any(
        e.get('type') == 'memory_created' and e.get('memory', {}).get('status') == 'auto_remembered'
        for e in events
    )
    async with replay.sessions() as db:
        mems = (await db.scalars(select(UserMemory).where(UserMemory.memory_key == 'weekly_review_slot'))).all()
        assert len(mems) == 1
        assert mems[0].review_status == 'confirmed' and mems[0].status == 'active'
        assert mems[0].memory_value == '我每周三晚上复盘'


@pytest.mark.parametrize('message', ['我想到一个反例', '今天的任务完成了吗', '不用记录，只解释', '怎么创建任务？',
                                     '这条命令怎么写？\n```text\n记笔记：重试\n```'])
@pytest.mark.parametrize('native', [None, ()])
async def test_ordinary_turns_do_not_authorize_a_draft(replay, native, message):
    replay.model.native = native
    replay.model.text = '先来看这个问题。'
    events, reply = await replay.send(message)
    assert reply['content'] == replay.model.text and not reply.get('drafts')
    assert not any(e.get('type') == 'draft_created' for e in events)
    async with replay.sessions() as db:
        uid = (await db.get(ChatConversation, replay.conversation_id)).user_id
    # Calling create_action_draft directly only stages a pending confirmation
    # draft (no regex gate) and NEVER mutates domain tables until /confirm.
    result = await create_action_draft(
        uid, replay.conversation_id, TURN_ID, 'add_daily_plan_items', 'add_daily_plan_items',
        dict(date='2026-12-18', items=[dict(title='待确认任务')]),
        sessionmaker=replay.sessions,
    )
    assert result.get('status') == 'pending'
    async with replay.sessions() as db:
        assert await db.scalar(select(Note.id)) is None


@pytest.mark.parametrize('decision', ['confirm', 'dismiss'])
@pytest.mark.parametrize('message', ['记笔记：分母不能为零', '记个笔记，分母不能为零'])
async def test_one_pending_note_and_retried_decision(replay, monkeypatch, message, decision):
    replay.model.native = ()
    provider = replay.model.provider()
    calls = []

    async def create(**body):
        calls.append(body)
        if len(calls) == 1:
            delta = {'tool_calls': [{'index': 0, 'type': 'function', 'id': 'draft-note-1', 'function': {
                'name': 'create_note',
                'arguments': json.dumps(dict(title='分母不能为零', content='分母不能为零')),
            }}]}
        else:
            delta = {'content': '已为你生成待确认笔记草案。'}

        async def frames():
            yield {'choices': [{'delta': delta, 'finish_reason': None}]}
            yield {'choices': [{'delta': {}, 'finish_reason': 'tool_calls' if 'tool_calls' in delta else 'stop'}]}

        return frames()

    provider.client.chat.completions.create = create
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    for _ in range(2):
        events, reply = await replay.send(message)
        draft, = reply['drafts']
        assert draft['payload']['content'] == '分母不能为零' and draft['status'] == 'pending'
        assert [e['draft']['id'] for e in events if e.get('type') == 'draft_created'] == [draft['id']]
    assert len(calls) == 2
    async with replay.sessions() as db:
        assert await db.scalar(select(Note.id)) is None
        assert (await db.scalars(select(ChatActionDraft.id))).all() == [draft['id']]
    for operation in (decision, 'confirm'):
        result = await replay.client.post(f"/api/chat/action-drafts/{draft['id']}/{operation}", json={})
        assert result.is_success, result.text
        assert result.json()['status'] == ('confirmed' if decision == 'confirm' else 'dismissed')
    async with replay.sessions() as db:
        assert (await db.scalars(select(Note.content))).all() == (['分母不能为零'] if decision == 'confirm' else [])
