"""Focused regressions for chat progress, tool safety and WAL enrichment."""
import asyncio
import json
from dataclasses import replace
from datetime import timedelta
from functools import partial
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent, ToolCallAssembler
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.database import Base
from app.models.chat import ChatActionDraft, ChatConversation, ChatMessage, ChatTurn
from app.models.notification import UserNotification
from app.models.session import Conversation, StudySession
from app.models.user import User
from app.routers.chat import ChatRequest
from app.services.chat_progress import save_chat_progress
from app.services.chat_turn_persistence import detect_and_create_wrong_questions
from app.services.coach_drafts import create_action_draft
from app.services.tool_registry import COACH_READ_TOOLS, ToolArguments, ToolSpec
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def wal_sessions(tmp_path):
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path / "chat.sqlite"}')

    @event.listens_for(engine.sync_engine, 'connect')
    def configure(connection, _):
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute('PRAGMA journal_mode=WAL')
        cursor.close()

    @event.listens_for(engine.sync_engine, 'begin')
    def begin(connection):
        # Force real read snapshots, including on Python's legacy SQLite driver.
        connection.exec_driver_sql('BEGIN')

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield sessions
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_new_turn_in_active_study_session_persists_and_refreshes_activity(wal_sessions):
    old = utc_now_db() - timedelta(minutes=5)
    async with wal_sessions() as db:
        user = User(username='active', email='active@example.com', hashed_password='x')
        db.add(user)
        await db.flush()
        study = StudySession(user_id=user.id, started_at=old, last_active_at=old)
        db.add(study)
        await db.commit()
        user_id, study_id = user.id, study.id
    body = ChatRequest(message='解释一下', study_session_id=study_id)
    result = await save_chat_progress(body=body, user_id=user_id, sessionmaker=wal_sessions)
    assert result['existed'] is False
    await save_chat_progress(body=body, user_id=user_id, content='解释', status='completed',
                             sessionmaker=wal_sessions)
    async with wal_sessions() as db:
        study = await db.get(StudySession, study_id)
        turn = await db.get(ChatTurn, str(body.turn_id))
        messages = (await db.scalars(select(Conversation).order_by(Conversation.id))).all()
        assert study.last_active_at > old
        assert study.last_active_at.tzinfo is None
        assert turn.study_session_id == study_id and turn.status == 'completed'
        assert [(m.role, m.content) for m in messages] == [('user', '解释一下'), ('assistant', '解释')]


@pytest.mark.parametrize('raw,invalid', [('{', True), ('{"query":', True), ('[]', True),
                                        ('null', True), ('{}', False), ('', False)])
def test_assembler_marks_invalid_json_without_rejecting_empty_arguments(raw, invalid):
    events = ToolCallAssembler().accept([
        NormalizedEvent('ToolCallStart', {'id': 'call', 'name': 'get_profile'}),
        NormalizedEvent('ToolCallArgsDelta', {'fragment': raw}),
        NormalizedEvent('Stop', {'reason': 'tool_use'}),
    ])
    call = next(e.data for e in events if e.type == 'ToolCallDone')
    assert bool(call.get('arguments_parse_error')) is invalid
    assert call['arguments'] == {}


def provider(codec):
    return SimpleNamespace(codec=codec, model='fake-model',
                           model_profile=resolve_profile('', 'fake-model'),
                           last_response_truncated=True)


async def run_test_turn(p, transport, execute, tools, records=None):
    return [item async for item in run_turn(
        provider=p, messages=[{'role': 'user', 'content': 'test'}], system_prompt='system',
        user_id=1, execute=execute, enabled_tools=tools, stream_transport=transport,
        records=records)]


@pytest.mark.parametrize('codec,wire,reason', [
    (ChatCompletionsCodec(), {'choices': [{'delta': {}, 'finish_reason': 'length'}]}, 'max_tokens'),
    (MessagesCodec(), {'type': 'message_delta', 'delta': {'stop_reason': 'max_tokens'}}, 'max_tokens'),
    (ResponsesCodec(), {'type': 'response.incomplete', 'response': {
        'incomplete_details': {'reason': 'max_output_tokens'}}}, 'max_output_tokens'),
])
def test_real_codec_truncation_stop_reasons(codec, wire, reason):
    stops = [e.data['reason'] for e in codec.parse_event(wire) if e.type == 'Stop']
    assert stops == [reason]


@pytest.mark.asyncio
@pytest.mark.parametrize('codec', [ChatCompletionsCodec(), MessagesCodec(), ResponsesCodec()])
@pytest.mark.parametrize('reason', ['length', 'max_tokens', 'max_output_tokens'])
async def test_truncated_round_marks_provider_and_never_dispatches_tools(codec, reason):
    p = provider(codec)

    async def stream(*_):
        yield NormalizedEvent('ToolCallDone', {'id': 'c', 'name': 'get_profile', 'arguments': {}})
        yield NormalizedEvent('Stop', {'reason': reason})

    async def execute(*_):
        pytest.fail('truncated tool batch must not execute')

    items = await run_test_turn(p, stream, execute, {'get_profile': COACH_READ_TOOLS['get_profile']})
    assert p.last_response_truncated is True
    assert items[-1]['reason'] == 'response_truncated'


@pytest.mark.asyncio
async def test_invalid_assembled_arguments_return_error_to_model_instead_of_executing():
    p = provider(ChatCompletionsCodec())
    requests = []

    async def stream(_, __, body):
        requests.append(body)
        if len(requests) == 1:
            for e in ToolCallAssembler().accept([
                NormalizedEvent('ToolCallStart', {'id': 'bad', 'name': 'get_profile'}),
                NormalizedEvent('ToolCallArgsDelta', {'fragment': '{"unfinished":'}),
                NormalizedEvent('Stop', {'reason': 'tool_use'}),
            ]):
                yield e
        else:
            yield NormalizedEvent('TextDelta', {'text': '参数无效'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def execute(*_):
        pytest.fail('invalid JSON must not become an executable empty object')

    records = []
    await run_test_turn(p, stream, execute, {'get_profile': COACH_READ_TOOLS['get_profile']}, records)
    assert records[0]['status'] == 'error'
    assert 'JSON' in records[0]['result_text']
    assert 'JSON' in json.dumps(requests[1])
    assert p.last_response_truncated is False


@pytest.mark.asyncio
async def test_writes_are_ordered_uncached_and_invalidate_reads_in_same_and_later_batches():
    tools = {
        'read_state': ToolSpec('read_state', 'read', ToolArguments),
        'write_state': ToolSpec('write_state', 'write', ToolArguments,
                                kind='practice_direct', parallel_safe=False),
    }
    rounds = [['read_state', 'read_state', 'write_state', 'read_state', 'write_state'],
              ['read_state', 'read_state']]
    round_index = 0
    version = 0
    observations = []
    active = 0

    async def stream(*_):
        nonlocal round_index
        if round_index < len(rounds):
            for index, name in enumerate(rounds[round_index]):
                yield NormalizedEvent('ToolCallDone', {'id': f'{round_index}-{index}',
                                                       'name': name, 'arguments': {}})
        round_index += 1
        yield NormalizedEvent('Stop', {'reason': 'tool_use' if round_index <= 2 else 'end'})

    async def execute(name, args):
        nonlocal version, active
        active += 1
        assert active == 1
        await asyncio.sleep(0)
        if name == 'write_state':
            version += 1
        observations.append((name, version))
        active -= 1
        return {'version': version}

    records = []
    await run_test_turn(provider(ChatCompletionsCodec()), stream, execute, tools, records)
    assert observations == [('read_state', 0), ('write_state', 1), ('read_state', 1),
                            ('write_state', 2), ('read_state', 2)]
    assert [r['status'] for r in records] == ['ok', 'cached', 'ok', 'ok', 'ok', 'ok', 'cached']


@pytest.mark.asyncio
async def test_parallel_unsafe_read_tool_serializes_batch():
    tools = {'get_profile': replace(COACH_READ_TOOLS['get_profile'], parallel_safe=False),
             'get_today_tasks': COACH_READ_TOOLS['get_today_tasks']}
    rounds = 0
    seen = []

    async def stream(*_):
        nonlocal rounds
        if rounds == 0:
            for name in tools:
                yield NormalizedEvent('ToolCallDone', {'id': name, 'name': name, 'arguments': {}})
        rounds += 1

    async def execute(name, args):
        seen.append(('start', name))
        await asyncio.sleep(0)
        seen.append(('end', name))
        return {}

    await run_test_turn(provider(ChatCompletionsCodec()), stream, execute, tools)
    assert seen == [('start', 'get_profile'), ('end', 'get_profile'),
                    ('start', 'get_today_tasks'), ('end', 'get_today_tasks')]


@pytest.mark.asyncio
async def test_wrong_detection_releases_wal_snapshot_before_llm_and_independent_draft_commit(
        wal_sessions, monkeypatch, caplog):
    async with wal_sessions() as db:
        user = User(username='wrong', email='wrong@example.com', hashed_password='x')
        db.add(user)
        await db.flush()
        conversation = ChatConversation(user_id=user.id, title='test')
        db.add(conversation)
        await db.flush()
        db.add(ChatMessage(conversation_id=conversation.id, turn_id='wrong-turn',
                           role='assistant', content='不正确，地球是圆的', status='completed'))
        await db.commit()
        user_id, conversation_id = user.id, conversation.id

    monkeypatch.setattr('app.services.coach_drafts.create_action_draft',
                        partial(create_action_draft, sessionmaker=wal_sessions))
    calls = []
    async with wal_sessions() as db:
        async def chat(**kwargs):
            calls.append(kwargs)
            assert not db.in_transaction(), 'LLM must not hold a WAL read snapshot'
            return json.dumps([{'content': '地球形状', 'answer': '圆的',
                                'explanation': '不是平的', 'evidence': '地球是平的'}])

        async def factory(**kwargs):
            # Real SELECT plus explicit BEGIN guarantees a stale WAL snapshot
            # without the rollback, rather than relying on driver defaults.
            assert await db.scalar(select(User.id).where(User.id == user_id)) == user_id
            return SimpleNamespace(chat=chat)

        await detect_and_create_wrong_questions('我认为地球是平的', '不正确，地球是圆的',
            conversation_id, db, user_id, turn_id='wrong-turn', create_provider_fn=factory)
        await db.commit()
    assert len(calls) == 1
    async with wal_sessions() as db:
        drafts = (await db.scalars(select(ChatActionDraft))).all()
        notifications = (await db.scalars(select(UserNotification))).all()
        assert len(drafts) == len(notifications) == 1
        assert drafts[0].status == 'pending'
        assert notifications[0].kind == 'wrong_question'
    assert '错题候选检测失败' not in caplog.text
