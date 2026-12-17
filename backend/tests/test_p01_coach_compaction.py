"""P01: slow model calls release pooled connections and stale digests cannot win."""
import asyncio
import time
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa: F401
from app.database import Base
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import ConversationSummary
from app.ai.model_profile import resolve_profile
from app.services.coach_chat_store import HistoryMessage, load_coach_history, prepare_context_window


@pytest_asyncio.fixture
async def store(tmp_path):
    engine = create_async_engine(
        'sqlite+aiosqlite:///' + str(tmp_path / 'p01.sqlite'),
        pool_size=1, max_overflow=0, pool_timeout=2)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        user = User(username='p01', email='p01@example.test', hashed_password='x', is_active=True)
        db.add(user)
        await db.flush()
        conversation = ChatConversation(user_id=user.id, title='P01')
        db.add(conversation)
        await db.flush()
        ids = user.id, conversation.id
        await db.commit()
    yield factory, *ids
    await engine.dispose()


def inputs():
    history = [HistoryMessage(100 + i, 'user' if i % 2 == 0 else 'assistant',
                              '数学定义与推导细节。' * 190) for i in range(20)]
    provider = SimpleNamespace(
        model_profile=resolve_profile('https://fake.example', 'fake', user={'context_window': 4000}),
        max_output_tokens=4096)
    return history, provider


@pytest.mark.asyncio
async def test_slow_parallel_models_release_single_pool_connection(store, monkeypatch):
    factory, owner, cid = store
    entered, release = asyncio.Event(), asyncio.Event()
    waiting = 0
    sessions = []

    async def digest(**_kwargs):
        nonlocal waiting
        assert all(not db.in_transaction() for db in sessions if db.info.get('waiting'))
        waiting += 1
        if waiting == 4:
            entered.set()
        await release.wait()
        return '已核实的累计摘要'

    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    history, provider = inputs()

    async def compact():
        async with factory() as db:
            sessions.append(db)
            # prepare_context_window reads and rolls back before entering digest.
            status = {}
            result = await prepare_context_window(
                db, owner, cid, history, {'role': 'user', 'content': '下一题'},
                '教练', provider, compact_status=status)
            await db.commit()
            return result[2]

    jobs = [asyncio.create_task(compact()) for _ in range(4)]
    await asyncio.wait_for(entered.wait(), timeout=5)
    assert all(not db.in_transaction() for db in sessions)
    elapsed = []
    for _ in range(20):
        start = time.perf_counter()
        async with factory() as db:
            assert await db.scalar(select(ChatConversation.id).where(ChatConversation.id == cid)) == cid
        elapsed.append(time.perf_counter() - start)
    p95 = sorted(elapsed)[18]
    print(f'P01 single-connection pool, 4 waiting models, read P95={p95 * 1000:.2f}ms')
    release.set()
    counts = await asyncio.gather(*jobs)
    assert sum(n > 0 for n in counts) == 1
    async with factory() as db:
        rows = (await db.scalars(select(ConversationSummary))).all()
        assert len(rows) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['delete', 'newer_digest', 'failure'])
async def test_model_wait_rechecks_owner_and_summary(store, monkeypatch, change):
    factory, owner, cid = store
    history, provider = inputs()

    async def digest(**_kwargs):
        assert not active.in_transaction()
        async with factory() as db:
            if change == 'delete':
                await db.execute(delete(ChatConversation).where(ChatConversation.id == cid))
            elif change == 'newer_digest':
                db.add(ConversationSummary(user_id=owner, conversation_id=cid,
                                           compaction_summary='并发更新的摘要', covers_until_message_id=999))
            await db.commit()
        if change == 'failure':
            raise RuntimeError('mock upstream unavailable')
        return '不能覆盖的旧摘要'

    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    async with factory() as active:
        if change == 'delete':
            with pytest.raises(HTTPException) as exc:
                await prepare_context_window(active, owner, cid, history,
                    {'role': 'user', 'content': '下一题'}, '教练', provider)
            assert exc.value.status_code == 404
        else:
            _, _, count = await prepare_context_window(active, owner, cid, history,
                {'role': 'user', 'content': '下一题'}, '教练', provider)
            assert count == 0
            await active.commit()
    async with factory() as db:
        summaries = (await db.scalars(select(ConversationSummary))).all()
        if change == 'newer_digest':
            assert [(s.compaction_summary, s.covers_until_message_id) for s in summaries] == [('并发更新的摘要', 999)]
        else:
            assert not summaries


@pytest.mark.asyncio
async def test_first_compression_cannot_publish_after_truncate_and_id_reuse(store, monkeypatch):
    factory, owner, cid = store
    history, provider = inputs()
    async with factory.begin() as seed:
        seed.add_all([ChatMessage(conversation_id=cid, **row.wire()) for row in history])

    async def digest(**kwargs):
        async with factory.begin() as writer:
            await writer.execute(delete(ChatMessage).where(ChatMessage.conversation_id == cid))
            writer.add_all([ChatMessage(id=row.id, conversation_id=cid, role=row.role, content='编辑后的内容')
                            for row in kwargs['messages']])
        return '不应再使用的历史'

    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    async with factory() as db:
        loaded = await load_coach_history(db, owner, cid)
        with pytest.raises(HTTPException) as exc:
            await prepare_context_window(db, owner, cid, loaded, {'role': 'user', 'content': '下一题'}, '教练', provider)
        assert exc.value.status_code == 409
        assert not db.in_transaction()
        assert await db.scalar(select(ConversationSummary)) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('needs_digest,reply_fails', [(False, False), (True, False), (True, True)])
async def test_sync_route_releases_reply_transaction_and_preserves_digest(
        store, monkeypatch, needs_digest, reply_fails):
    """Exercise the real sync route, ORM expiration and digest persistence.

    A one-connection pool proves another request can read during BOTH external
    calls. A successful digest must already be committed before the reply call,
    even if the reply later fails and the request dependency rolls back.
    """
    from unittest.mock import AsyncMock
    from sqlalchemy import inspect
    from app.routers import chat

    factory, owner, cid = store
    async with factory.begin() as seed:
        for index in range(20 if needs_digest else 2):
            seed.add(ChatMessage(
                conversation_id=cid, role='user' if index % 2 == 0 else 'assistant',
                content=('数学定义与推导细节。' * 190 if needs_digest else '简短一轮'),
                status='completed',
            ))
    monkeypatch.setattr(chat, '_resolve_materials_and_build_prompt',
                        AsyncMock(return_value=('你是教练', [], [])))
    monkeypatch.setattr(chat, 'search_note_context', AsyncMock(return_value=[]))
    digest_calls, reply_calls = [], []
    _, provider = inputs()

    async def digest(**kwargs):
        assert not active.in_transaction()
        # This acquires the ONLY pool connection while the digest provider runs.
        async with factory() as independent:
            assert await independent.scalar(select(ChatConversation.id).where(
                ChatConversation.id == cid)) == cid
        digest_calls.append(kwargs)
        return '同步入口持久摘要'

    async def reply(**kwargs):
        assert not active.in_transaction()
        assert inspect(current_user).expired
        async with factory() as independent:
            persisted = (await independent.scalars(select(ConversationSummary).where(
                ConversationSummary.user_id == owner,
                ConversationSummary.conversation_id == cid))).all()
            assert len(persisted) == int(needs_digest)
            if needs_digest:
                assert persisted[0].compaction_summary == '同步入口持久摘要'
                assert persisted[0].summary is None
                assert persisted[0].covers_until_message_id > 0
        reply_calls.append(kwargs)
        if needs_digest:
            assert '同步入口持久摘要' in kwargs['system_prompt']
        assert kwargs['messages'][-1] == {'role': 'user', 'content': '下一题'}
        if reply_fails:
            raise RuntimeError('mock reply unavailable')
        return '同步回复完成'

    provider.chat = reply
    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    monkeypatch.setattr(chat.AIProviderFactory, 'create_provider', AsyncMock(return_value=provider))
    async with factory() as active:
        # A real attached User, not SimpleNamespace: rollback expires it and
        # any later current_user.id access would cause async implicit I/O.
        current_user = await active.get(User, owner)
        body = chat.ChatRequest(message='下一题', conversation_id=cid)
        if reply_fails:
            with pytest.raises(HTTPException) as error:
                await chat.chat_send_sync(body, active, current_user)
            assert error.value.status_code == 500
        else:
            response = await chat.chat_send_sync(body, active, current_user)
            assert response.reply == '同步回复完成'
        assert not active.in_transaction()
        # Simulate get_db's exception path / caller closing without a commit.
        await active.rollback()
    assert len(digest_calls) == int(needs_digest)
    assert len(reply_calls) == 1
    async with factory() as independent:
        persisted = (await independent.scalars(select(ConversationSummary))).all()
        assert len(persisted) == int(needs_digest)
