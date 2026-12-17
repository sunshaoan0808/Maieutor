"""The three new migrations must work on both supported database engines."""
import json
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_external_connector_migration import (
    isolated_database_url,
    migrated_database,
    migrated_database_url,
)

from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.coach_settlement import CoachSettlementProposal
from app.models.memory import ConversationSummary
from app.models.user import User
from app.services.coach_idle_digest_worker import idle_digest_candidates
from app.services.coach_session_state import (
    execute_session_tool,
    publish_session_state,
    read_session_state,
)
from app.services.session_settlement_service import settle_conversation_session
from app.utils.utc import utc_now_db

__all__ = ['isolated_database_url', 'migrated_database', 'migrated_database_url']


@pytest.mark.asyncio
async def test_regeneration_preserves_original_until_publish_on_migrated_schema(migrated_database):
    from app.routers.chat import ChatRequest
    from app.services.chat_progress import save_chat_progress
    sessions = async_sessionmaker(migrated_database, expire_on_commit=False)
    async with sessions.begin() as db:
        user = User(username='test-retry', email='retry@example.test', hashed_password='offline')
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title='课堂')
        db.add(conv)
        await db.flush()
        uid, cid = user.id, conv.id
    params = dict(user_id=uid, sessionmaker=sessions)
    old = ChatRequest(conversation_id=cid, message='原问题')
    await save_chat_progress(body=old, **params)
    await save_chat_progress(body=old, content='原讲解', status='completed', **params)
    async with sessions() as db:
        reply_id = await db.scalar(select(ChatMessage.id).where(ChatMessage.role == 'assistant'))
    new = ChatRequest(conversation_id=cid, message='编辑后', replace_reply_id=reply_id)
    await save_chat_progress(body=new, **params)
    await save_chat_progress(body=new, content='新', **params)
    async with sessions() as db:
        assert (await db.get(ChatMessage, reply_id)).content == '原讲解'
    await save_chat_progress(body=new, content='新讲解', status='completed', **params)
    async with sessions() as db:
        assert (await db.scalars(select(ChatMessage.content).where(ChatMessage.conversation_id == cid)
                                 .order_by(ChatMessage.id))).all() == ['编辑后', '新讲解']
        assert (await db.get(ChatTurn, str(old.turn_id))).status == 'superseded'


@pytest.mark.asyncio
async def test_state_and_settlement_on_migrated_database(migrated_database, monkeypatch):
    factory = async_sessionmaker(migrated_database, expire_on_commit=False)
    monkeypatch.setattr('app.database.async_session_maker', factory)
    now = utc_now_db()
    async with factory.begin() as db:
        user = User(username='test-lesson', email='lesson@example.test', hashed_password='offline')
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, updated_at=now - timedelta(hours=1), title='缓存复用')
        db.add(conv)
        await db.flush()
        uid, cid = user.id, conv.id
        db.add(ChatTurn(id='test-lesson', user_id=uid, conversation_id=cid,
                        request_hash='offline', status='streaming', updated_at=now))
        db.add(ChatMessage(role='user', content='第二章上下文工程', conversation_id=cid, turn_id='test-lesson'))
    result = await execute_session_tool(uid, cid, 'test-lesson', 'update_session_state', {
        'changes': [{'op': 'set_focus', 'mode': 'initial', 'scope': '第二章', 'point': '上下文工程',
                     'evidence': [{'ref': 'current_user', 'quote': '第二章'}]}]}, call_id='focus')
    assert result['status'] == 'staged'
    async with factory.begin() as db:
        (await db.get(ChatTurn, 'test-lesson')).status = 'completed'
        db.add(ChatMessage(role='assistant', content='先看缓存复用。', conversation_id=cid, turn_id='test-lesson'))
        await db.flush()
        await publish_session_state(db, uid, cid, 'test-lesson', completed=True)
    async with factory() as db:
        assert (await read_session_state(db, uid, cid))['focus']['point'] == '上下文工程'
        assert not await idle_digest_candidates(db, now=now)

        class Provider:
            async def chat(self, **request):
                assert '上下文工程' in request['messages'][0]['content']
                return json.dumps({'summary': '本窗停点', 'cards': [], 'wrong_questions': [], 'memories': []})

        result = await settle_conversation_session(db, uid, cid, provider=Provider())
        await db.commit()
        assert result['status'] == 'settled'
        assert (await db.scalar(select(CoachSettlementProposal))).status == 'done'
        summary = await db.scalar(select(ConversationSummary))
        assert summary.summary == '本窗停点' and summary.compaction_summary is None
