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
@pytest.mark.parametrize("keep_count", [0, 1, 2, 99])
async def test_r1_legacy_truncate_endpoint_is_blocked_and_preserves_all_history(seeded, keep_count):
    """R1: Old browser tabs calling legacy /truncate must receive 409 and never wipe messages."""
    s = seeded
    response = await s.client.post(f"/api/conversations/{s.conv_id}/truncate", json={"keep_count": keep_count})
    assert response.status_code == 409, response.text
    async with s.factory() as db:
        rows = (await db.scalars(select(ChatMessage).order_by(ChatMessage.id))).all()
        assert len(rows) == 4
        assert [m.content for m in rows] == [
            "kept-turn:user", "kept-turn:assistant", "removed-turn:user", "removed-turn:assistant"
        ]
        assert await db.scalar(select(func.count()).select_from(ChatUIBlock)) == 2


@pytest.mark.asyncio
async def test_r9_submitted_question_set_blocks_replacement_and_skips_unanswered_fork_clone(seeded):
    """R9: Submitted practice answers cannot be silently wiped by replacement or cloned as unanswered in a fork."""
    from app.models.learning_event import LearningEvent
    from app.services.chat_question_sets import _QSET_SOURCE, _QSET_SUBMITTED_EVENT
    from app.services.chat_replacement import replacement_target

    s = seeded
    async with s.factory.begin() as db:
        msgs = (await db.scalars(select(ChatMessage).where(
            ChatMessage.conversation_id == s.conv_id,
        ).order_by(ChatMessage.id))).all()
        last_assistant = msgs[-1]
        db.add(ChatUIBlock(
            user_id=s.owner_id,
            conversation_id=s.conv_id,
            source_message_id=last_assistant.id,
            block_id="qs_submitted",
            version=1,
            payload={"kind": "question_set", "block_id": "qs_submitted", "action": "submit_inline", "questions": []},
        ))
        db.add(LearningEvent(
            user_id=s.owner_id,
            event_type=_QSET_SUBMITTED_EVENT,
            source=_QSET_SOURCE,
            event_data={
                "conversation_id": s.conv_id,
                "message_id": int(last_assistant.id),
                "block_id": "qs_submitted",
                "question_id": 1,
            },
        ))

    # 1. Direct in-place replacement targeting the answered reply must be rejected with 409
    async with s.factory() as db:
        with pytest.raises(HTTPException) as err:
            await replacement_target(db, s.conv_id, int(last_assistant.id))
        assert err.value.status_code == 409

    # 2. Forking a conversation with that answered block must NOT clone it as an unanswered card
    fork_resp = await s.client.post(f"/api/conversations/{s.conv_id}/fork", json={"title": "分支测试"})
    assert fork_resp.status_code == 200, fork_resp.text
    fork_id = fork_resp.json()["id"]
    async with s.factory() as db:
        fork_blocks = (await db.scalars(select(ChatUIBlock).where(ChatUIBlock.conversation_id == fork_id))).all()
        assert all(b.block_id != "qs_submitted" for b in fork_blocks)
        # Non-submitted blocks from earlier turns are still preserved
        assert len(fork_blocks) == 2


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
