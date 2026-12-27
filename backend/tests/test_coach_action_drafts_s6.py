"""S6: a model may draft but only an authenticated POST can change study data."""
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.models  # noqa: F401
from app.database import Base
from app.models.user import User
from app.models.chat import ChatConversation, ChatMessage, ChatActionDraft
from app.models.note import Note
from app.models.anki import AnkiCard
from app.services.coach_drafts import create_action_draft, decide_action_draft, get_drafts_for_messages
from app.services.tool_registry import COACH_DRAFT_TOOLS
from app.config import settings


@pytest_asyncio.fixture
async def fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'KNOWLEDGE_V2_ENABLED', False)
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path/'s6.sqlite'))
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        a = User(username='s6-a', email='s6-a@example.test', hashed_password='x')
        b = User(username='s6-b', email='s6-b@example.test', hashed_password='x')
        db.add_all([a, b])
        await db.flush()
        conv = ChatConversation(user_id=a.id, title='确认草案')
        db.add(conv)
        await db.flush()
        turn_id = str(uuid4())
        db.add(ChatMessage(conversation_id=conv.id, turn_id=turn_id, role='user', content='把例子整理成一条笔记'))
        response = ChatMessage(conversation_id=conv.id, turn_id=turn_id,
                               role='assistant', content='', status='streaming')
        db.add(response)
        await db.flush()
        owner, outsider, cid, mid = a.id, b.id, conv.id, response.id
        await db.commit()
    yield factory, owner, outsider, cid, mid, turn_id
    await engine.dispose()


@pytest.mark.asyncio
async def test_draft_creates_no_domain_records_then_confirm_once(fixture):
    factory, owner, outsider, cid, mid, turn_id = fixture
    payload = {'title': '换元法', 'content': '变量替换的例子', 'tags': ['数学']}
    draft = await create_action_draft(owner, cid, turn_id, 'tool-c1',
                                      'create_note', payload, sessionmaker=factory)
    again = await create_action_draft(owner, cid, turn_id, 'tool-c1',
                                      'create_note', payload, sessionmaker=factory)
    assert draft['id'] == again['id'] and draft['status'] == 'pending'
    async with factory() as db:
        assert await db.scalar(select(func.count(Note.id))) == 0
        visible = await get_drafts_for_messages(db, owner, cid, [mid])
        assert len(visible[mid]) == 1
        with pytest.raises(HTTPException) as exc:
            await decide_action_draft(db, outsider, draft['id'], 'confirm')
        assert exc.value.status_code == 404

    async with factory() as db:
        updated = await decide_action_draft(db, owner, draft['id'], 'confirm')
        assert updated['status'] == 'confirmed'
        assert updated['result']['status'] == 'created'
        repeated = await decide_action_draft(db, owner, draft['id'], 'confirm')
        assert repeated['status'] == 'confirmed'
        assert await db.scalar(select(func.count(Note.id))) == 1


@pytest.mark.asyncio
async def test_dismiss_never_writes_and_cannot_confirm_afterwards(fixture):
    factory, owner, _, cid, _, turn_id = fixture
    draft = await create_action_draft(owner, cid, turn_id, 'tool-c2',
                                      'create_review_cards',
                                      {'cards': [{'front': 'Q', 'back': 'A'}]},
                                      sessionmaker=factory)
    async with factory() as db:
        dismissed = await decide_action_draft(db, owner, draft['id'], 'dismiss')
        assert dismissed['status'] == 'dismissed'
        ignored = await decide_action_draft(db, owner, draft['id'], 'confirm')
        assert ignored['status'] == 'dismissed'
        assert await db.scalar(select(func.count(AnkiCard.id))) == 0


@pytest.mark.asyncio
async def test_user_confirm_creates_review_cards_using_existing_scheduler(fixture):
    factory, owner, _, cid, _, turn_id = fixture
    draft = await create_action_draft(owner, cid, turn_id, 'tool-c3',
                                      'create_review_cards',
                                      {'cards': [{'front': 'Q', 'back': 'A'}]},
                                      sessionmaker=factory)
    async with factory() as db:
        result = await decide_action_draft(db, owner, draft['id'], 'confirm')
        assert result['result']['created']['cards']
        assert result['result']['route'] == '/anki'
        assert await db.scalar(select(func.count(AnkiCard.id))) == 1


def test_all_draft_tool_schemas_are_closed_and_require_confirmation():
    assert set(COACH_DRAFT_TOOLS) == {
        'create_note', 'create_goal_tasks', 'add_daily_plan_items',
        'create_review_cards', 'add_wrong_question', 'propose_study_plan',
        'import_material', 'add_concept_links', 'complete_task', 'create_learning_roadmap',
        'manage_memories', 'update_learner_dna', 'update_note', 'organize_materials',
        'update_review_card', 'update_wrong_question', 'update_task'}
    for spec in COACH_DRAFT_TOOLS.values():
        assert spec.kind == 'write_draft' and spec.requires_confirmation
        assert spec.arguments.model_json_schema().get('additionalProperties') is False
        with pytest.raises(Exception):
            spec.validate({'user_id': 123}, user_id=7)


@pytest.mark.asyncio
@pytest.mark.parametrize('codec_type', ['chat_completions', 'responses', 'messages'])
async def test_draft_tool_generates_event_without_calling_domain_write(codec_type):
    from types import SimpleNamespace
    from app.ai.codecs import ChatCompletionsCodec, ResponsesCodec, MessagesCodec
    from app.ai.codecs.base import NormalizedEvent
    from app.ai.model_profile import resolve_profile
    from app.ai.turn_runtime import run_turn
    codes = {'chat_completions': ChatCompletionsCodec,
             'responses': ResponsesCodec, 'messages': MessagesCodec}
    codec = codes[codec_type]()
    provider = SimpleNamespace(codec=codec, model='fake-model',
                               model_profile=resolve_profile('', 'fake-model'))
    spec = COACH_DRAFT_TOOLS['create_note']
    rounds = []
    async def transport(prov, target_codec, body):
        rounds.append(body)
        if len(rounds) == 1:
            yield NormalizedEvent('ToolCallDone', {
                'id': 'proposal-1', 'name': 'create_note',
                'arguments': {'title': '微积分', 'content': '先看例子'}})
        else:
            yield NormalizedEvent('TextDelta', {'text': '我帮你准备了一份草案'})

    calls = []
    async def execute(name, args, *, call_id=None):
        calls.append((name, args, call_id))
        assert call_id == 'proposal-1'
        return {'id': 11, 'intent': name, 'status': 'pending', 'payload': args}

    records = []
    result = [ev async for ev in run_turn(
        provider=provider, messages=[{'role': 'user', 'content': '创建笔记'}],
        system_prompt='只生成草案', user_id=5, execute=execute,
        enabled_tools={'create_note': spec}, stream_transport=transport,
        records=records)]
    events = [ev for ev in result if isinstance(ev, dict) and ev.get('type') == 'draft_created']
    assert len(events) == 1
    assert events[0]['draft']['status'] == 'pending'
    assert calls[0][2] == 'proposal-1'
    assert records[0]['draft_id'] == 11


@pytest.mark.asyncio
async def test_chat_agent_search_concepts_returns_graph_route():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.agents.chat_agent import ChatAgent

    agent = ChatAgent()
    captured: dict = {}

    async def fake_router_search(ctx, query, limit, *, tool, source_type, route):
        captured.update(tool=tool, source_type=source_type, route=route, query=query, limit=limit)
        return {'tool': tool, 'query': query, 'items': [{'id': 7, 'title': '闭包', 'route': route}]}

    agent._router_search = AsyncMock(side_effect=fake_router_search)
    ctx = SimpleNamespace(db=None, user_id=1, conversation_id=None, payload={})
    res = await agent._search_concepts(ctx, '闭包', 5)
    assert captured['route'] == '/graph'
    assert res['items'][0]['route'] == '/graph'
