import json
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, delete, inspect, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
import app.models  # noqa
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.memory import ConversationSummary
from app.ai.model_profile import resolve_profile
from app.services.coach_chat_store import (
    HistoryMessage, assemble_history_window, estimate_wire_messages, plan_context_budget,
    load_coach_history, persist_tool_receipts, tool_process_for_messages,
    prepare_context_window, proactive_compact_conversation, get_tool_receipt,
)
from app.services.context_builder import ContextBundle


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
        summary = await db.scalar(select(ConversationSummary).where(
            ConversationSummary.conversation_id == cid))
        assert summary.covers_until_message_id >= original[-1].id
        assert messages[-1] == {'role': 'user', 'content': '新问题'}


def test_migration_keeps_legacy_and_mcp_checkpoints_without_claiming_coverage():
    path = Path(__file__).resolve().parents[1] / 'alembic/versions/20261217_106_coach_compaction_summary.py'
    migration = runpy.run_path(str(path))
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        conn.exec_driver_sql('CREATE TABLE conversation_summaries (summary TEXT, covers_until_message_id INTEGER, '
                             'digest_until_message_id INTEGER, settled_until_message_id INTEGER)')
        conn.exec_driver_sql("INSERT INTO conversation_summaries VALUES ('ambiguous', 10, 20, 30), "
                             "('MCP checkpoint', NULL, NULL, NULL)")
        migration['upgrade']()
        migration['upgrade']()
        assert conn.exec_driver_sql('SELECT * FROM conversation_summaries').all() == [
            ('ambiguous', 10, 20, 30, None), ('MCP checkpoint', None, None, None, None)]
        migration['downgrade']()
        assert 'compaction_summary' not in {c['name'] for c in inspect(conn).get_columns('conversation_summaries')}
    engine.dispose()


def _provider(tokens):
    return SimpleNamespace(model_profile=resolve_profile('', 'test', user={'context_window': tokens}))


def _assemble(messages, digest):
    diag = {'included_fragments': ['conversation_digest'] if digest else [], 'verification_ok': True}
    return '本窗：上下文工程\n' + digest, ContextBundle([], {'prompt_assembly': diag}), diag


@pytest.mark.asyncio
@pytest.mark.parametrize('saved_digest', [False, True])
async def test_older_turn_retry_cannot_consume_or_publish_a_digest_across_the_hole(store, monkeypatch, saved_digest):
    factory, owner, _, cid, _, active = store
    digest = AsyncMock(return_value='有缺口的摘要')
    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    async with factory() as db:
        db.add_all([ChatMessage(conversation_id=cid, role=role, content=text) for role, text in (
            ('user', '后来的问题' * 1200), ('assistant', '后来的回复'),
            ('user', '最新追问'), ('assistant', '最新答复'))])
        await db.flush()
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active)
        if saved_digest:
            db.add(ConversationSummary(user_id=owner, conversation_id=cid,
                                       compaction_summary='第二轮正在发', covers_until_message_id=history[-1].id))
        await db.commit()
        prompt, messages, bundle, _, count = await assemble_history_window(
            db, owner, cid, history, {'role': 'user', 'content': '重试'}, _provider(4000),
            assemble=_assemble, tool_declarations=None)
        assert not count and '第二轮正在发' not in prompt
        digest.assert_not_awaited()
        assert [m['content'] for m in messages] == ['最新追问', '最新答复', '重试']
        assert bundle.diagnostics['history_window']['fallback_reason'] == 'excluded_turn'


@pytest.mark.asyncio
async def test_short_course_keeps_every_pair_regardless_of_all_three_cursors(store):
    factory, owner, _, cid, _, active = store
    async with factory() as db:
        db.add_all([ChatMessage(conversation_id=cid, role=role, content=f'KV Cache {i} {role}')
                    for i in range(22) for role in ('user', 'assistant')])
        await db.flush()
        before = await load_coach_history(db, owner, cid, exclude_turn_id=active)
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, summary='课后摘要',
                                   compaction_summary='其他模型的压缩', covers_until_message_id=before[-3].id,
                                   digest_until_message_id=before[-1].id, settled_until_message_id=before[-1].id))
        await db.flush()
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active)
        assert history == before
        current = {'role': 'user', 'content': '这里的缓存和 CPU 一样吗？'}
        prompt, messages, bundle, _, n = await assemble_history_window(
            db, owner, cid, history, current, _provider(32000), assemble=_assemble, tool_declarations=[])
        assert messages == [row.wire() for row in before] + [current]
        assert '摘要' not in prompt and '压缩' not in prompt and not n
        assert bundle.diagnostics['history_window']['retained_turns'] == 23


@pytest.mark.asyncio
async def test_one_large_pair_can_be_precompressed_without_disappearing_from_the_next_request(store, monkeypatch):
    factory, owner, _, _, _, _ = store
    provider = _provider(8000)
    provider.chat = AsyncMock(return_value='{"summary":"只供小窗口使用"}')
    provider.max_output_tokens = 2048
    provider.aclose = AsyncMock()
    monkeypatch.setattr('app.ai.factory.AIProviderFactory.create_provider', AsyncMock(return_value=provider))
    async with factory() as db:
        conv = ChatConversation(user_id=owner, title='长材料的第一问')
        db.add(conv)
        await db.flush()
        cid = conv.id
        db.add_all([ChatMessage(conversation_id=cid, role='user', content='上下文工程' * 820),
                    ChatMessage(conversation_id=cid, role='assistant', content='先讲 KV Cache。')])
        await db.commit()
        assert await proactive_compact_conversation(db, owner, cid)
        await db.commit()
        provider.aclose.assert_awaited_once()
        summary = await db.scalar(select(ConversationSummary))
        history = await load_coach_history(db, owner, cid)
        assert summary.covers_until_message_id == history[-1].id and summary.compaction_summary == '只供小窗口使用'
        assert summary.summary is summary.digest_until_message_id is summary.settled_until_message_id is None
        current = {'role': 'user', 'content': '这里是指什么？'}
        prompt, messages, bundle, _, n = await assemble_history_window(
            db, owner, cid, history, current, _provider(8000), assemble=_assemble, tool_declarations=[])
        assert not n and '只供小窗口使用' not in prompt and messages == [r.wire() for r in history] + [current]
        assert bundle.diagnostics['history_window']['retained_turns'] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [None, 'trimmed', 'missing', 'isolated', 'degraded', 'mismatched', 'over_budget'])
async def test_actual_prompt_controls_coverage_and_restores_complete_pairs(store, failure):
    factory, owner, _, cid, _, _ = store
    history = [HistoryMessage(i + 1, role, f'私密原文{i}：' + '问答' * 90) for i, role in
               enumerate(['user', 'assistant'] * 24)]
    current = {'role': 'user', 'content': '这里呢？'}
    calls = []

    def assemble(messages, digest):
        calls.append((messages, digest))
        text, bundle, diag = _assemble(messages, digest)
        if digest and failure:
            if failure == 'trimmed':
                diag['trimmed_fragments'] = ['conversation_digest']
            elif failure == 'missing':
                diag['included_fragments'] = []
            elif failure == 'isolated':
                diag['isolated_fragments'] = ['conversation_digest']
            elif failure == 'degraded':
                diag['degraded_to_safe_fallback'] = True
            elif failure == 'mismatched':
                text = text[:-5]
            else:
                text += '长' * 5000
        return text, bundle, diag

    async with factory() as db:
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, summary='课后摘要',
                                   compaction_summary='压缩专用' + '甲' * 550, covers_until_message_id=history[-5].id,
                                   digest_until_message_id=history[-1].id))
        await db.flush()
        provider = _provider(4000)
        tools = [{'name': 'search', 'description': '工具说明' * 25}]
        prompt, messages, bundle, plan, n = await assemble_history_window(
            db, owner, cid, history, current, provider, assemble=assemble, tool_declarations=tools)
        assert n == 0 and '课后摘要' not in prompt
        assert messages[:-1] == calls[-1][0] and messages[-1] == current
        assert messages[0]['role'] == 'user' and messages[-2]['role'] == 'assistant'
        assert messages[:-1] == [row.wire() for row in history[-(len(messages) - 1):]]
        assert plan == plan_context_budget(provider, prompt, current, tool_declarations=tools)
        assert plan.fixed + estimate_wire_messages(messages[:-1]) < plan.compress_at
        diag = bundle.diagnostics['history_window']
        assert diag['digest_included'] is (failure is None)
        assert diag['retained_turns'] == (len(messages) - 1) // 2
        assert diag['first_message_id'] == history[1 - len(messages)].id
        assert diag['last_message_id'] == history[-1].id
        assert all(text not in json.dumps(diag, ensure_ascii=False) for text in ('私密原文', '压缩专用', '这里呢'))
        if failure:
            assert len(messages) - 1 > len(calls[1][0])
            assert calls[-1][1] == '' and '压缩专用' not in prompt and '本窗' in prompt
            assert diag['fallback_reason'] and diag['covers_until_message_id'] is None
            assert diag['uncovered_messages'] == len(history) - len(messages) + 1
        else:
            assert '压缩专用' in prompt and diag['covers_until_message_id'] == history[-5].id
            assert diag['uncovered_messages'] == 0


@pytest.mark.asyncio
async def test_recovery_does_not_trade_the_last_pair_for_new_optional_context(store):
    factory, owner, _, cid, _, _ = store
    history = [HistoryMessage(1, 'user', '早期原文' * 1500), HistoryMessage(2, 'assistant', '早期答复'),
               HistoryMessage(3, 'user', '不是 CPU，是 Agent。'), HistoryMessage(4, 'assistant', 'KV Cache' * 250)]
    current = {'role': 'user', 'content': '这个缓存呢？'}

    def assemble(messages, digest):
        prompt, bundle, diag = _assemble(messages, '')  # The optional digest dropped out.
        if len(messages) < len(history) and not digest:
            prompt += '低优先级资料' * 460
        return prompt, bundle, diag

    async with factory() as db:
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, compaction_summary='压缩内容',
                                   covers_until_message_id=4))
        await db.flush()
        prompt, messages, bundle, plan, count = await assemble_history_window(
            db, owner, cid, history, current, _provider(4000), assemble=assemble, tool_declarations=None)
        assert not count and '压缩内容' not in prompt and '低优先级' not in prompt and '本窗' in prompt
        assert messages == [row.wire() for row in history[-2:]] + [current]
        assert plan.fixed + estimate_wire_messages(messages[:-1]) < plan.compress_at
        assert bundle.diagnostics['history_window']['fallback_reason'] == 'digest_missing'


@pytest.mark.asyncio
async def test_incremental_compaction_counts_the_actual_previous_digest(store, monkeypatch):
    factory, owner, _, cid, _, _ = store
    previous = '旧压缩' * 300
    history = [HistoryMessage(1, 'user', '早期原文' * 1500), HistoryMessage(2, 'assistant', '早期答复')]
    history += [HistoryMessage(i + 3, role, '新内容' * 60) for i, role in enumerate(['user', 'assistant'] * 6)]
    digest = AsyncMock(return_value='更新后的完整压缩')
    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    async with factory() as db:
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, summary='课后专用', compaction_summary=previous,
                                   covers_until_message_id=2, digest_until_message_id=history[-1].id))
        await db.commit()
        messages, prompt, count = await prepare_context_window(
            db, owner, cid, history, {'role': 'user', 'content': '后来呢？'}, '教练', _provider(4000))
        assert 0 < count < len(history) - 2
        assert digest.await_args.kwargs['previous'] == previous
        assert digest.await_args.kwargs['messages'] == history[2:2 + count]
        assert '更新后的完整压缩' in prompt and '课后专用' not in prompt
        assert messages[-3:-1] == [row.wire() for row in history[-2:]]
        stored = await db.scalar(select(ConversationSummary))
        assert stored.covers_until_message_id == history[1 + count].id
        assert stored.digest_until_message_id == history[-1].id and stored.summary == '课后专用'


@pytest.mark.asyncio
@pytest.mark.parametrize('bad_response', ['truncated', '{"summary":"unfinished', '{}', '{"summary":[]}'])
async def test_incomplete_first_batch_never_advances_coverage(store, bad_response):
    factory, owner, _, cid, _, _ = store
    provider = _provider(4000)
    provider.max_output_tokens = 4096
    history = [HistoryMessage(1, 'user', '上次问'), HistoryMessage(2, 'assistant', '上次答'),
               HistoryMessage(3, 'user', '旧原文' * 2000), HistoryMessage(4, 'assistant', '旧答复'),
               HistoryMessage(5, 'user', '我问的是 Agent。'), HistoryMessage(6, 'assistant', 'KV Cache。')]

    async def chat(**_kwargs):
        first = provider.chat.await_count == 1
        provider.last_response_truncated = first and bad_response == 'truncated'
        if first and not provider.last_response_truncated:
            return bad_response
        return '{"summary":"不能当成已覆盖"}'

    provider.chat = AsyncMock(side_effect=chat)
    async with factory() as db:
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, compaction_summary='有效旧摘要',
                                   covers_until_message_id=2))
        await db.commit()
        messages, prompt, count = await prepare_context_window(
            db, owner, cid, history, {'role': 'user', 'content': '然后呢？'}, '教练', provider)
        assert not count and provider.chat.await_count == 1 and provider.max_output_tokens == 4096
        assert '不能当成已覆盖' not in prompt and '有效旧摘要' not in prompt
        assert messages[:-1] == [row.wire() for row in history[-2:]]
        stored = await db.scalar(select(ConversationSummary))
        assert stored.compaction_summary == '有效旧摘要' and stored.covers_until_message_id == 2


@pytest.mark.asyncio
async def test_legacy_summary_rebuilt_only_from_originals_and_oversize_body_never_sent(store, monkeypatch):
    factory, owner, _, cid, _, active = store
    digest = AsyncMock(return_value='长摘要' * 2000)
    monkeypatch.setattr('app.services.conversation_digest.digest_history_slice', digest)
    async with factory() as db:
        await db.execute(delete(ChatMessage).where(ChatMessage.turn_id == active))
        db.add_all([ChatMessage(conversation_id=cid, role=role, content=f'原文{i}' + '甲' * 350)
                    for i in range(18) for role in ('user', 'assistant')])
        await db.flush()
        history = await load_coach_history(db, owner, cid, exclude_turn_id=active)
        last = history[-1].id
        db.add(ConversationSummary(user_id=owner, conversation_id=cid, summary='MCP 或旧提炼',
                                   covers_until_message_id=last, digest_until_message_id=last,
                                   settled_until_message_id=last))
        await db.commit()
        prompt, messages, bundle, _, count = await assemble_history_window(
            db, owner, cid, history, {'role': 'user', 'content': '继续'}, _provider(4000),
            assemble=_assemble, tool_declarations=None)
        assert count and digest.await_args.kwargs['previous'] == ''
        assert digest.await_args.kwargs['messages'] == history[:count]
        assert '摘要' not in prompt and 'MCP' not in prompt
        assert messages[-3:-1] == [row.wire() for row in history[-2:]]
        assert bundle.diagnostics['history_window']['fallback_reason'] == 'digest_over_budget'
        stored = await db.scalar(select(ConversationSummary))
        assert stored.compaction_summary == digest.return_value
        assert stored.covers_until_message_id == history[count - 1].id
        assert stored.summary == 'MCP 或旧提炼'
        assert stored.digest_until_message_id == stored.settled_until_message_id == last


@pytest.mark.asyncio
async def test_independent_never_consults_history_even_when_caller_supplies_it():
    current = {'role': 'user', 'content': '复测'}
    rows = [HistoryMessage(1, 'user', '旧答案' * 2000)]
    db = AsyncMock()
    prompt, messages, bundle, _, count = await assemble_history_window(
        db, 1, 2, rows, current, _provider(4000), assemble=_assemble, tool_declarations=[], independent=True)
    assert not db.mock_calls
    assert messages == [current] and '旧答案' not in prompt and not count
    assert bundle.diagnostics['history_window']['retained_turns'] == 0


def test_image_reservation_is_per_image_and_independent_of_transport_size():
    def cost(*sizes):
        return estimate_wire_messages([{'role': 'user', 'content': [
            {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + 'x' * n}}
            for n in sizes]}])
    assert cost(100) == cost(100000)
    assert cost(100, 100) - cost(100) >= 1000
