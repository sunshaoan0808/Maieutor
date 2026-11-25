"""Archived chats remain intact; project assignment is owner-scoped."""
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.chat import ChatConversation, ChatProject, ChatMessage
from app.models.user import User
from app.routers.conversations import (
    ConversationCreate, ConversationUpdate, create_conversation,
    list_conversations, update_conversation,
)


@pytest.mark.asyncio
async def test_archive_restore_does_not_delete_messages_and_filters_lists(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "archive.sqlite"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="archive_owner", email="owner@archive.invalid", hashed_password="h", is_active=True)
            db.add(owner)
            await db.flush()
            conv = ChatConversation(user_id=owner.id, title="RAG 笔记整理")
            db.add(conv)
            await db.flush()
            db.add(ChatMessage(conversation_id=conv.id, role="user", content="这是原始聊天消息"))
            await db.flush()

            opts = dict(project_id=None, search=None, unfiled=False, skip=0, limit=50, db=db, current_user=owner)
            before = await list_conversations(archived=False, **opts)
            assert [item["id"] for item in before] == [conv.id]

            updated = await update_conversation(conv.id, ConversationUpdate(is_archived=True), db=db, current_user=owner)
            assert updated["is_archived"] is True
            assert await list_conversations(archived=False, **opts) == []
            archived = await list_conversations(archived=True, **opts)
            assert len(archived) == 1 and archived[0]["id"] == conv.id
            assert archived[0]["is_archived"] is True
            assert await db.scalar(
                __import__("sqlalchemy").select(ChatMessage.content).where(ChatMessage.conversation_id == conv.id)
            ) == "这是原始聊天消息"

            await update_conversation(conv.id, ConversationUpdate(is_archived=False), db=db, current_user=owner)
            restored = await list_conversations(archived=False, **opts)
            assert len(restored) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_create_and_move_refuse_foreign_projects(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "owner.sqlite"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="conv_owner", email="conv_owner@archive.invalid", hashed_password="h", is_active=True)
            stranger = User(username="proj_owner", email="proj_owner@archive.invalid", hashed_password="h", is_active=True)
            db.add_all([owner, stranger])
            await db.flush()
            foreign = ChatProject(user_id=stranger.id, name="其他用户的项目")
            own = ChatProject(user_id=owner.id, name="我的项目")
            db.add_all([foreign, own])
            await db.flush()

            with pytest.raises(HTTPException) as create_error:
                await create_conversation(ConversationCreate(title="x", project_id=foreign.id), db=db, current_user=owner)
            assert create_error.value.status_code == 404

            created = await create_conversation(ConversationCreate(title="x", project_id=own.id), db=db, current_user=owner)
            assert created["project_id"] == own.id
            with pytest.raises(HTTPException) as move_error:
                await update_conversation(created["id"], ConversationUpdate(project_id=foreign.id), db=db, current_user=owner)
            assert move_error.value.status_code == 404
            still_own = await db.get(ChatConversation, created["id"])
            assert still_own.project_id == own.id

            moved = await update_conversation(created["id"], ConversationUpdate(project_id=None), db=db, current_user=owner)
            assert moved["project_id"] is None
            unfiled = await list_conversations(
                project_id=None, unfiled=True, archived=False, search=None,
                skip=0, limit=50, db=db, current_user=owner,
            )
            assert len(unfiled) == 1 and unfiled[0]["id"] == created["id"]
    finally:
        await engine.dispose()
