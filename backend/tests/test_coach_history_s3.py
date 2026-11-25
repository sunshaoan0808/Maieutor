import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
import app.models  # noqa
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.memory import ConversationSummary
from app.ai.model_profile import resolve_profile
from app.services.coach_chat_store import (
    load_coach_history, persist_tool_receipts, tool_process_for_messages,
    prepare_context_window, get_tool_receipt,
)


@pytest_asyncio.fixture
async def store(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path/'chat.sqlite'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        owner = User(username='s3-owner', email='s3@example.test', hashed_password='x', is_active=True)
        other = User(username='s3-other', email='other@example.test', hashed_password='x', is_active=True)
        db.add_all([owner, other])
        await db.flush()
        c = ChatConversation(user_id=owner.id, title='课题')
        db.add(c)
        await db.flush()
        owner_id, other_id, conv_id = owner.id, other.id, c.id
        id1 = str(uuid4())
        id2 = str(uuid4())
        db.add_all([
            ChatMessage(conversation_id=conv_id, role='user', content='第一轮问', turn_id=id1),
            ChatMessage(conversation_id=conv_id, role='assistant', content='第一轮答', turn_id=id1),
            ChatMessage(conversation_id=conv_id, role='user', content='第二轮正在发', turn_id=id2),
            ChatMessage(conversation_id=conv_id, role='assistant', content='', turn_id=id2, status='streaming'),
            ChatTurn(id=id2, user_id=owner_id, conversation_id=conv_id,
                     status='streaming', request_hash='x' * 64, updated_at=__import__('datetime').datetime.utcnow())
        ])
        await db.commit()
    yield factory, owner_id, other_id, conv_id, id1, id2
    await engine.dispose()


@pytest.mark.asyncio
async def test_owned_history_ignores_current_turn_and_client_data(store):
    factory, owner, other, cid, old_turn, active_turn = store
    async with factory() as db:
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active_turn)
        assert [(m.role, m.content) for m in history] == [
            ('user', '第一轮问'), ('assistant', '第一轮答')]
        with pytest.raises(HTTPException) as exc:
            await load_coach_history(db, other, cid)
        assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_receipts_round_trip_and_owner_boundary(store):
    factory, owner, other, cid, old_turn, active_turn = store
    async with factory() as db:
        from sqlalchemy import select
        message = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == cid, ChatMessage.turn_id == old_turn,
            ChatMessage.role == 'assistant'))
        mid = message.id
    record = dict(call_id='tool-1', round=1, call_index=0, tool_name='search_notes',
                  args={'query': '积分'}, status='ok', result_text='原文内容',
                  result_digest='找到一条', sources=[{'id': 1}], duration_ms=12)
    await persist_tool_receipts(owner, cid, old_turn, [record], sessionmaker=factory)
    await persist_tool_receipts(owner, cid, old_turn, [record], sessionmaker=factory)
    async with factory() as db:
        from sqlalchemy import select
        messages = (await db.scalars(select(ChatMessage).where(ChatMessage.id == mid))).all()
        visible = await tool_process_for_messages(db, owner, cid, messages)
        assert len(visible[mid]) == 1
        assert visible[mid][0]['summary'] == '找到一条'
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active_turn)
        assert '记录 ' in history[-1].content
        from app.models.chat import ChatToolCall
        record_id = (await db.scalars(select(ChatToolCall.id))).first()
        assert (await get_tool_receipt(db, owner, record_id)).result_text == '原文内容'
        assert await get_tool_receipt(db, other, record_id) is None


@pytest.mark.asyncio
async def test_context_stays_whole_until_threshold_then_uses_ai_digest(store):
    factory, owner, _, cid, _, active_turn = store
    profile = resolve_profile('https://fake.example', 'fake', user={'context_window': 4000})
    received = []
    class Summarizer:
        def __init__(self):
            self.model_profile = profile
            self.max_output_tokens = 4096
        async def chat(self, messages, system_prompt, temperature):
            received.append(messages[0]['content'])
            return json.dumps({'summary': '过去讨论了积分换元，已理解定义'})
    provider = Summarizer()
    async with factory() as db:
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active_turn)
        messages, prompt, n = await prepare_context_window(
            db, owner, cid, history, {'role': 'user', 'content': '新问题'},
            '你是教练', provider)
        assert n == 0 and len(messages) == 3 and not received
        # Add enough turns to cross 80% of the effective 4k window.
        original = history
        big = original + [
            type(original[0])(id=100 + i, role='user' if i % 2 == 0 else 'assistant',
                              content='数学定义与推导细节。' * 190)
            for i in range(20)]
        messages, prompt, n = await prepare_context_window(
            db, owner, cid, big, {'role': 'user', 'content': '新问题'},
            '你是教练', provider)
        assert n > 0 and len(messages) < len(big) + 1 and received
        assert '过去讨论了积分换元' in prompt
        summary = await db.scalar(__import__('sqlalchemy').select(ConversationSummary).where(
            ConversationSummary.conversation_id == cid))
        assert summary.covers_until_message_id >= original[-1].id
        assert messages[-1] == {'role': 'user', 'content': '新问题'}
