"""S4 digest contract: due policy, source validation, memory approval boundary."""
import json
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa: F401
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ConversationSummary, UserMemory
from app.models.user import User
from app.ai.model_profile import resolve_profile
from app.services.conversation_digest_service import run_conversation_digest


@pytest_asyncio.fixture
async def fixture(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path / 'digest.db'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        owner = User(username='digest-user', email='digest-user@test.local',
                     hashed_password='x', is_active=True)
        db.add(owner)
        await db.flush()
        c = ChatConversation(user_id=owner.id, title='新对话')
        db.add(c)
        await db.flush()
        ids = []
        for _ in range(4):
            u = ChatMessage(conversation_id=c.id, role='user',
                            content='我喜欢先看例子，我有时候焦虑，也觉得概率比较难。')
            a = ChatMessage(conversation_id=c.id, role='assistant', content='先从例子来理解概率。')
            db.add_all([u, a])
            await db.flush()
            ids.append(u.id)
        db.add(UserMemory(user_id=owner.id, memory_key='learning_order',
                          memory_value='先看理论', review_status='confirmed',
                          status='active', is_locked=1))
        user_id, conv_id = owner.id, c.id
        await db.commit()
    yield factory, user_id, conv_id, ids
    await engine.dispose()


def payload(ids):
    return {
        'title': '概率学习',
        'summary': '用户喜欢先看例子，目前在学习概率，仍有困惑。',
        'topics': ['概率'], 'decisions': ['先举例再讲定义'],
        'memory_candidates': [
            {'key': 'learning_pref', 'value': '先看例子', 'category': 'preference',
             'kind': 'stated', 'importance': 'high', 'sensitive': False,
             'evidence_message_ids': [ids[0]], 'evidence_text': '我喜欢先看例子'},
            {'key': 'mental_health', 'value': '焦虑', 'category': 'weakness',
             'kind': 'stated', 'importance': 'low', 'sensitive': False,
             'evidence_message_ids': [ids[1]], 'evidence_text': '我有时候焦虑'},
            {'key': 'probability_weak', 'value': '概率薄弱', 'category': 'weakness',
             'kind': 'inferred', 'importance': 'low', 'sensitive': False,
             'evidence_message_ids': [ids[2]], 'evidence_text': ''},
            {'key': 'learning_order', 'value': '先看例子', 'category': 'preference',
             'kind': 'stated', 'importance': 'low', 'sensitive': False,
             'evidence_message_ids': [ids[3]], 'evidence_text': '我喜欢先看例子'},
            {'key': 'fabricated', 'value': '完全不在用户原文中的肯定事实',
             'kind': 'stated', 'evidence_message_ids': [ids[2]],
             'evidence_text': '未提供的文字'}
        ]}


@pytest.mark.asyncio
async def test_digest_auto_stated_but_stage_sensitive_inferred_and_conflicts(fixture, monkeypatch):
    factory, user_id, conv_id, ids = fixture
    calls = []
    class Provider:
        model = 'mock-cheap-model'
        max_output_tokens = 8192
        model_profile = resolve_profile('', 'mock', user={'context_window': 40000})
        async def chat(self, messages, system_prompt, temperature):
            calls.append(messages)
            return json.dumps(payload(ids), ensure_ascii=False)
    async def provider_factory(**kwargs):
        assert kwargs['user_id'] == user_id and kwargs['scenario'] == 'conversation_digest'
        return Provider()
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', provider_factory)
    async with factory() as db:
        out = await run_conversation_digest(db, user_id, conv_id)
        assert out['status'] == 'digested' and calls
        await db.commit()
    async with factory() as db:
        memories = (await db.scalars(select(UserMemory).where(UserMemory.user_id == user_id))).all()
        by_key = {m.memory_key: m for m in memories if m.source_type in ('auto_policy', 'conversation_digest')}
        assert by_key['learning_pref'].review_status == 'confirmed'
        assert by_key['learning_pref'].confirmed_by == 'auto'
        assert by_key['mental_health'].review_status == 'staged'
        assert by_key['probability_weak'].review_status == 'staged'
        assert by_key['learning_order'].status == 'staged'
        assert 'fabricated' in by_key  # unverified is staged, never auto
        assert by_key['fabricated'].status == 'staged'
        summary = await db.scalar(select(ConversationSummary).where(
            ConversationSummary.conversation_id == conv_id))
        assert summary.digest_until_message_id is not None
        assert summary.covers_until_message_id is None  # S3 compaction is independent
        assert summary.decisions == '["先举例再讲定义"]'
        again = await run_conversation_digest(db, user_id, conv_id)
        assert again['status'] == 'not_due'
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_digest_waits_for_four_turns_or_large_tokens(fixture, monkeypatch):
    factory, owner, cid, ids = fixture
    from sqlalchemy import delete
    async with factory() as db:
        await db.execute(delete(ChatMessage).where(ChatMessage.id > ids[1]))
        out = await run_conversation_digest(db, owner, cid)
        assert out['status'] == 'not_due'
