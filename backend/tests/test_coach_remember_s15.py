"""P2 direct 'remember' tool never stores facts without an explicit user utterance."""
from __future__ import annotations

from uuid import uuid4
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa
from app.database import Base
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import UserMemory, ChatMemoryEvent
from app.services.coach_remember import remember_direct_statement
from app.services.tool_registry import COACH_READ_TOOLS


@pytest_asyncio.fixture
async def memory_db(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path/'remember.db'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        owner = User(username='r-user', email='r-user@test.local', hashed_password='x')
        other = User(username='r-other', email='r-other@test.local', hashed_password='x')
        db.add_all([owner, other])
        await db.flush()
        conv = ChatConversation(user_id=owner.id, title='记忆验证')
        db.add(conv)
        await db.flush()
        uid, other_id, cid = owner.id, other.id, conv.id
        await db.commit()
    yield factory, uid, other_id, cid
    await engine.dispose()


async def add_turn(factory, cid, text):
    tid = str(uuid4())
    async with factory() as db:
        db.add_all([
            ChatMessage(conversation_id=cid, turn_id=tid, role='user', content=text),
            ChatMessage(conversation_id=cid, turn_id=tid, role='assistant',
                        content='', status='streaming'),
        ])
        await db.commit()
    return tid


@pytest.mark.asyncio
async def test_remember_immediate_with_real_owner_evidence_and_no_four_turn_delay(memory_db):
    factory, owner, other, cid = memory_db
    tid = await add_turn(factory, cid, '请记住我晚上 9 点后才有空')
    values = COACH_READ_TOOLS['remember'].validate(
        {'key': 'available_time', 'value': '晚上 9 点后才有空'}, user_id=owner)
    outcome = await remember_direct_statement(owner, cid, tid, values, sessionmaker=factory)
    assert outcome['status'] == 'auto_remembered'
    async with factory() as db:
        row = await db.scalar(select(UserMemory).where(
            UserMemory.id == outcome['id'], UserMemory.user_id == owner))
        assert row.memory_value == '晚上 9 点后才有空'
        assert row.review_status == 'confirmed'
        assert row.confirmed_by == 'auto'
        events = (await db.scalars(select(ChatMemoryEvent).where(
            ChatMemoryEvent.user_id == owner))).all()
        assert len(events) == 1
    assert (await remember_direct_statement(
        owner, cid, tid, values, sessionmaker=factory))['status'] == 'already_saved_or_rejected'


@pytest.mark.asyncio
async def test_remember_stages_sensitive_fact_and_enforces_owner(memory_db):
    factory, owner, other, cid = memory_db
    tid = await add_turn(factory, cid, '记住我最近焦虑')
    args = {'key': 'mood_note', 'value': '最近焦虑'}
    result = await remember_direct_statement(owner, cid, tid, args, sessionmaker=factory)
    assert result['status'] == 'needs_confirmation'
    async with factory() as db:
        memory = await db.get(UserMemory, result['id'])
        assert memory.review_status == 'staged'
    with pytest.raises(ValueError, match='conversation_not_owned'):
        await remember_direct_statement(other, cid, tid, args, sessionmaker=factory)


@pytest.mark.asyncio
async def test_remember_uses_same_silent_progress_replacement_policy(memory_db):
    factory, owner, _, cid = memory_db
    for chapter in ('第一章', '第二章'):
        value = f'正在学习{chapter}'
        tid = await add_turn(factory, cid, f'请记住我{value}')
        result = await remember_direct_statement(owner, cid, tid,
            {'key': 'current_chapter', 'value': value, 'category': 'goal'}, sessionmaker=factory)
        assert result['status'] == 'auto_remembered'
    async with factory() as db:
        rows = (await db.scalars(select(UserMemory).where(
            UserMemory.user_id == owner).order_by(UserMemory.id))).all()
        assert [row.status for row in rows] == ['superseded', 'active']


@pytest.mark.asyncio
async def test_remember_rejects_model_hallucination_and_nonexplicit_user_intent(memory_db):
    factory, owner, _, cid = memory_db
    tid = await add_turn(factory, cid, '帮我解释概率')
    with pytest.raises(ValueError, match='explicit_remember_request_required'):
        await remember_direct_statement(owner, cid, tid,
                                        {'key': 'random', 'value': '概率'}, sessionmaker=factory)
    tid = await add_turn(factory, cid, '记住我喜欢举例')
    with pytest.raises(ValueError, match='memory_value_must_appear'):
        await remember_direct_statement(owner, cid, tid,
                                        {'key': 'fake', 'value': '我身价几千万'}, sessionmaker=factory)
    tid = await add_turn(factory, cid, '不要记住我喜欢游戏')
    with pytest.raises(ValueError, match='explicit_remember_request_required'):
        await remember_direct_statement(owner, cid, tid,
                                        {'key': 'game', 'value': '喜欢游戏'}, sessionmaker=factory)
    async with factory() as db:
        assert not (await db.scalars(select(UserMemory).where(
            UserMemory.user_id == owner))).all()
