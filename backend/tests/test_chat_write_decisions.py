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


@pytest.mark.parametrize('message, expected', [('不用记录，只解释', 0), ('把刚才的结论记成一条笔记', 1),
                                               ('先解释定义域，再帮我记一条笔记', 1)])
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
    # Even a spurious model tool call for this turn must not create a proposal.
    for name, args in [('create_note', dict(title='猜测', content='错误的候选')),
                       ('add_daily_plan_items', dict(date='2026-12-18', items=[dict(title='猜测')]))]:
        result = await create_action_draft(uid, replay.conversation_id, TURN_ID, name, name, args,
                                           sessionmaker=replay.sessions)
        assert result.get('status') == 'not_executed'
    async with replay.sessions() as db:
        assert await db.scalar(select(ChatActionDraft.id)) is None
        assert await db.scalar(select(Note.id)) is None


@pytest.mark.parametrize('decision', ['confirm', 'dismiss'])
@pytest.mark.parametrize('message', ['记笔记：分母不能为零', '记个笔记，分母不能为零'])
async def test_one_pending_note_and_retried_decision(replay, message, decision):
    for _ in range(2):
        events, reply = await replay.send(message)
        draft, = reply['drafts']
        assert draft['payload']['content'] == '分母不能为零' and draft['status'] == 'pending'
        assert [e['draft']['id'] for e in events if e.get('type') == 'draft_created'] == [draft['id']]
    assert not replay.model.calls
    async with replay.sessions() as db:
        assert await db.scalar(select(Note.id)) is None
        assert (await db.scalars(select(ChatActionDraft.id))).all() == [draft['id']]
    for operation in (decision, 'confirm'):
        result = await replay.client.post(f"/api/chat/action-drafts/{draft['id']}/{operation}", json={})
        assert result.is_success, result.text
        assert result.json()['status'] == ('confirmed' if decision == 'confirm' else 'dismissed')
    async with replay.sessions() as db:
        assert (await db.scalars(select(Note.content))).all() == (['分母不能为零'] if decision == 'confirm' else [])
