import ipaddress
import json
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa: F401
from app.database import Base
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage, ChatToolCall
from app.models.memory import ConversationSummary, UserMemory
from app.models.coach import CoachPreference
from app.services.coach_conversation_search import (
    cross_conversation_enabled, recent_conversations_block,
    search_conversations, read_conversation,
)
from app.utils.outbound_url import resolve_public_web_addresses, validate_public_web_url
from app.services.tool_registry import COACH_READ_TOOLS


@pytest_asyncio.fixture
async def dataset(tmp_path):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path/'search.sqlite'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        a = User(username='s5-a', email='s5-a@test.local', hashed_password='x')
        b = User(username='s5-b', email='s5-b@test.local', hashed_password='x')
        db.add_all([a, b])
        await db.flush()
        c1 = ChatConversation(user_id=a.id, title='第一段数学')
        c2 = ChatConversation(user_id=a.id, title='第二段积分')
        c3 = ChatConversation(user_id=b.id, title='其他用户积分')
        db.add_all([c1, c2, c3])
        await db.flush()
        c1.updated_at = c2.updated_at = c3.updated_at = datetime.utcnow()
        db.add_all([
            ChatMessage(conversation_id=c1.id, role='user', content='极限的定义是什么'),
            ChatMessage(conversation_id=c1.id, role='assistant', content='极限的形式化定义'),
            ChatMessage(conversation_id=c2.id, role='user', content='换元积分的例子'),
            ChatMessage(conversation_id=c2.id, role='assistant', content='从三角换元入手'),
            ChatMessage(conversation_id=c3.id, role='user', content='换元积分的私密笔记'),
            ConversationSummary(user_id=a.id, conversation_id=c2.id,
                                summary='积分与三角换元的个人学习摘要'),
            UserMemory(user_id=a.id, memory_key='study_style', memory_value='先看例子',
                       status='staged', review_status='staged'),
            UserMemory(user_id=b.id, memory_key='secret', memory_value='隔壁人的隐私',
                       status='active', review_status='confirmed'),
        ])
        owner, other, current, previous, secret = a.id, b.id, c1.id, c2.id, c3.id
        await db.commit()
    yield factory, owner, other, current, previous, secret
    await engine.dispose()


@pytest.mark.asyncio
async def test_search_and_read_obey_owner_and_privacy_toggle(dataset):
    factory, owner, other, current, previous, secret = dataset
    async with factory() as db:
        assert await cross_conversation_enabled(db, owner)
        result = await search_conversations(db, owner, '换元', current_id=current)
        assert any(x['conversation_id'] == previous for x in result['results'])
        assert not any(x['conversation_id'] == secret for x in result['results'])
        assert (await read_conversation(db, owner, secret, current_id=current))['error']
        assert (await read_conversation(db, owner, previous, current_id=current))['messages']
        recent = await recent_conversations_block(db, owner, current)
        assert '第二段积分' in recent
        db.add(CoachPreference(user_id=owner, cross_conversation_enabled=False))
        await db.flush()
        result = await search_conversations(db, owner, '换元', current_id=current)
        assert not result['results']
        assert (await read_conversation(db, owner, previous, current_id=current))['error']
        assert await recent_conversations_block(db, owner, current) == ''
        assert (await read_conversation(db, owner, current, current_id=current))['messages']


@pytest.mark.parametrize('url', [
    'http://127.0.0.1/admin', 'http://169.254.169.254/latest/meta-data',
    'http://[::1]/', 'ftp://public.test/', 'https://alice:secret@public.test/',
    'https://example.com:22/', 'http://localhost/', 'http://db.internal/',
])
def test_url_validation_blocks_private_and_credential_targets(url):
    with pytest.raises(ValueError):
        validate_public_web_url(url)


def test_dns_check_is_global_even_in_dev(monkeypatch):
    monkeypatch.setattr('app.utils.outbound_url._is_public_deployment', lambda: False)
    monkeypatch.setattr('app.utils.outbound_url._resolve_host',
                        lambda host: ('127.0.0.1', '8.8.8.8'))
    with pytest.raises(ValueError):
        resolve_public_web_addresses('rebinding.example')
    monkeypatch.setattr('app.utils.outbound_url._resolve_host',
                        lambda host: ('8.8.8.8', '1.1.1.1'))
    assert resolve_public_web_addresses('valid.example') == ('8.8.8.8', '1.1.1.1')


def test_new_read_tools_have_closed_owner_scoped_schemas():
    for name in ('search_conversations', 'read_conversation', 'read_material', 'get_tool_result',
                 'get_review_queue', 'get_goals_and_plans', 'get_study_stats', 'fetch_url'):
        spec = COACH_READ_TOOLS[name]
        assert spec.arguments.model_json_schema()['additionalProperties'] is False
        with pytest.raises(ValueError):
            spec.validate({'user_id': 2}, user_id=1)
