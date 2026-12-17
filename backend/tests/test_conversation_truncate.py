"""In-place truncation with real foreign keys and subsequent chat sends."""
from contextlib import ExitStack
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from app.services.chat_progress import save_chat_progress
from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.chat import (
    ChatActionDraft, ChatConversation, ChatExecutionResume, ChatMessage,
    ChatToolCall, ChatTurn,
)
from app.models.chat_ui_block import ChatUIBlock
from app.models.coach_session_state import CoachSessionState
from app.models.memory import ConversationSummary
from app.models.execution_journal import ChatExecutionEvent
from app.models.side_thread import ChatSideThread
from app.models.user import User
from app.routers import conversations
from app.routers.chat import ChatRequest, chat_send
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def seeded(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'truncate.sqlite'}")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        owner = User(username="truncate", email="truncate@example.test", hashed_password="h")
        stranger = User(username="stranger", email="stranger@example.test", hashed_password="h")
        db.add_all([owner, stranger])
        await db.flush()
        conv = ChatConversation(user_id=owner.id, title="Keep title", summary="Old summary",
                                updated_at=datetime(2020, 1, 1))
        db.add(conv)
        await db.flush()
        for turn_id in ("kept-turn", "removed-turn"):
            db.add(ChatTurn(id=turn_id, user_id=owner.id, conversation_id=conv.id,
                            request_hash="hash", status="completed", updated_at=utc_now_db()))
        await db.flush()
        messages = [
            ChatMessage(conversation_id=conv.id, turn_id=turn_id, role=role,
                        content=f"{turn_id}:{role}")
            for turn_id in ("kept-turn", "removed-turn") for role in ("user", "assistant")
        ]
        db.add_all(messages)
        await db.flush()
        for index, turn_id in enumerate(("kept-turn", "removed-turn")):
            message_id = messages[index * 2 + 1].id
            db.add_all([
                ChatToolCall(user_id=owner.id, conversation_id=conv.id, message_id=message_id,
                             turn_id=turn_id, call_id="call", round=1, call_index=0,
                             tool_name="read_material", status="completed"),
                ChatUIBlock(user_id=owner.id, conversation_id=conv.id, source_message_id=message_id,
                            block_id=turn_id, version=1, payload={}),
                ChatExecutionEvent(user_id=owner.id, conversation_id=conv.id, turn_id=turn_id,
                                   seq=1, type="completed", payload={}),
            ])
        db.add_all([
            ChatToolCall(user_id=owner.id, conversation_id=conv.id, message_id=None,
                         turn_id="removed-turn", call_id="unfinished", round=2, call_index=0,
                         tool_name="read_material", status="running"),
            ChatExecutionResume(source_turn_id="removed-turn", resumed_turn_id="resume",
                                user_id=owner.id, conversation_id=conv.id),
            ChatActionDraft(user_id=owner.id, conversation_id=conv.id, message_id=messages[-1].id,
                            turn_id="removed-turn", tool_call_id="draft", intent="create_note",
                            payload="{}"),
            ChatSideThread(user_id=owner.id, conversation_id=conv.id, term="retained clarification"),
        ])
        owner_id, stranger_id, conv_id = owner.id, stranger.id, conv.id

    app = FastAPI()
    app.include_router(conversations.router, prefix="/api/conversations")

    async def override_db():
        async with factory.begin() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=owner_id)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield SimpleNamespace(client=client, factory=factory, app=app, owner_id=owner_id,
                                  stranger_id=stranger_id, conv_id=conv_id)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_retry_is_private_until_completed_and_cannot_replace_a_newer_reply(seeded):
    s = seeded
    path = f'/api/conversations/{s.conv_id}'
    async def visible():
        return (await s.client.get(path)).json()['messages']

    before = await visible()
    async def start():
        body = ChatRequest(message='new', conversation_id=s.conv_id, replace_reply_id=before[-1]['id'])
        args = dict(body=body, user_id=s.owner_id, sessionmaker=s.factory)
        await save_chat_progress(**args)
        await save_chat_progress(**args, content='partial')
        return args

    failed = await start()
    assert await visible() == before
    await save_chat_progress(**failed, content='partial', status='interrupted')
    assert await visible() == before
    winner, loser = await start(), await start()
    await save_chat_progress(**winner, content='successful', status='completed')
    with pytest.raises(HTTPException) as error:
        await save_chat_progress(**loser, content='stale', status='completed')
    assert error.value.status_code == 409
    await save_chat_progress(**loser, content='stale', status='interrupted')
    after = await visible()
    assert after[:2] == before[:2]
    assert [m['content'] for m in after[2:]] == ['new', 'successful']
    assert all(m['status'] == 'completed' for m in after)


@pytest.mark.asyncio
async def test_late_progress_cannot_resurrect_a_truncated_turn(seeded):
    s = seeded
    old = dict(body=ChatRequest(message='A', conversation_id=s.conv_id), user_id=s.owner_id, sessionmaker=s.factory)
    await save_chat_progress(**old)
    result = await s.client.post(f'/api/conversations/{s.conv_id}/truncate', json={'keep_count': 4})
    assert result.json()['deleted_count'] == 2
    await save_chat_progress(body=ChatRequest(message='B', conversation_id=s.conv_id), user_id=s.owner_id, sessionmaker=s.factory)
    for status in ['streaming', 'interrupted', 'completed']:
        with pytest.raises(HTTPException) as err:
            await save_chat_progress(**old, content='late', status=status)
        assert err.value.status_code == 409
    async with s.factory() as db:
        assert await db.get(ChatTurn, str(old['body'].turn_id)) is None
        assert (await db.scalars(select(ChatMessage.content).order_by(ChatMessage.id))).all()[4:] == ['B', '']


@pytest.mark.asyncio
async def test_truncate_cleans_only_suffix_and_can_send_again(seeded):
    s = seeded
    async with s.factory.begin() as db:
        end = await db.scalar(select(func.max(ChatMessage.id)))
        db.add(ConversationSummary(
            user_id=s.owner_id, conversation_id=s.conv_id, summary='removed-turn',
            compaction_summary='removed-turn', covers_until_message_id=end,
            digest_until_message_id=end, settled_until_message_id=end,
        ))
        db.add(CoachSessionState(user_id=s.owner_id, conversation_id=s.conv_id, revision=1,
                                 focus={'point': 'removed-turn'}, observations={}))
    response = await s.client.post(f"/api/conversations/{s.conv_id}/truncate", json={"keep_count": 2})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": s.conv_id, "kept_count": 2, "deleted_count": 2}
    async with s.factory() as db:
        conv = await db.get(ChatConversation, s.conv_id)
        assert conv.summary is None
        assert await db.get(CoachSessionState, (s.owner_id, s.conv_id)) is None
        summary = await db.scalar(select(ConversationSummary))
        assert summary.compaction_summary is None and summary.summary is None
        assert summary.covers_until_message_id is None
        assert summary.digest_until_message_id == summary.settled_until_message_id == 2
        assert conv.title == "Keep title" and conv.updated_at > datetime(2020, 1, 1)
        assert [m.content for m in (await db.scalars(select(ChatMessage).order_by(ChatMessage.id))).all()] == [
            "kept-turn:user", "kept-turn:assistant"]
        for model in (ChatToolCall, ChatUIBlock, ChatTurn, ChatExecutionEvent, ChatSideThread):
            assert await db.scalar(select(func.count()).select_from(model)) == 1
        assert await db.scalar(select(func.count()).select_from(ChatExecutionResume)) == 0
        assert (await db.scalar(select(ChatActionDraft))).message_id is None

    class Provider:
        max_context_tokens = None

        async def chat_stream(self, **kwargs):
            yield "New answer"

    with ExitStack() as stack:
        for name, replacement in (
            ("app.database.async_session_maker", s.factory),
            ("app.routers.chat._resolve_materials_and_build_prompt", AsyncMock(return_value=("", [], []))),
            ("app.routers.chat.search_note_context", AsyncMock(return_value=[])),
            ("app.routers.chat.detect_progress_feedback", AsyncMock(return_value=None)),
            ("app.routers.chat.enrich_streamed_chat_turn", AsyncMock()),
            ("app.routers.chat.AIProviderFactory.create_provider", AsyncMock(return_value=Provider())),
        ):
            stack.enter_context(patch(name, replacement))
        async with s.factory() as db:
            response = await chat_send(ChatRequest(message="Try again", conversation_id=s.conv_id),
                                       db, SimpleNamespace(id=s.owner_id))
            frames = [frame async for frame in response.body_iterator]
        assert any("[DONE]" in frame for frame in frames), frames
    async with s.factory() as db:
        rows = (await db.scalars(select(ChatMessage).order_by(ChatMessage.id))).all()
        assert [m.content for m in rows] == [
            "kept-turn:user", "kept-turn:assistant", "Try again", "New answer"]
        assert all(m.conversation_id == s.conv_id for m in rows)
        assert await db.scalar(select(func.count()).select_from(ChatConversation)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("keep_count,remaining,deleted", [(0, 0, 4), (1, 1, 3), (99, 4, 0)])
async def test_truncate_boundaries(seeded, keep_count, remaining, deleted):
    s = seeded
    response = await s.client.post(f"/api/conversations/{s.conv_id}/truncate", json={"keep_count": keep_count})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": s.conv_id, "kept_count": remaining, "deleted_count": deleted}
    async with s.factory() as db:
        assert await db.scalar(select(func.count()).select_from(ChatMessage)) == remaining
        conv = await db.get(ChatConversation, s.conv_id)
        assert conv.summary == (None if deleted else "Old summary")
        if keep_count == 1:
            assert (await db.scalar(select(ChatMessage))).turn_id is None
        if keep_count == 0:
            for model in (ChatTurn, ChatToolCall, ChatUIBlock, ChatExecutionEvent, ChatExecutionResume):
                assert await db.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.asyncio
async def test_truncate_owner_isolation_and_validation(seeded):
    s = seeded
    url = f"/api/conversations/{s.conv_id}/truncate"
    for payload in ({"keep_count": -1}, {}):
        assert (await s.client.post(url, json=payload)).status_code == 422
    s.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=s.stranger_id)
    assert (await s.client.post(url, json={"keep_count": 0})).status_code == 404
    assert (await s.client.post("/api/conversations/999999/truncate", json={"keep_count": 0})).status_code == 404
    async with s.factory() as db:
        assert await db.scalar(select(func.count()).select_from(ChatMessage)) == 4
