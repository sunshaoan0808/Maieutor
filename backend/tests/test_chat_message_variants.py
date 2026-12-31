"""Tests for Alembic 20261227_113 and retry message variant preservation/switching."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.config import settings
from app.database import Base, get_db
from app.models.chat import (
    ChatConversation,
    ChatMessage,
    ChatToolCall,
    ChatTurn,
)
from app.models.chat_ui_block import ChatUIBlock
from app.models.user import User
from app.routers import conversations
from app.routers.chat import ChatRequest
from app.services.chat_progress import save_chat_progress


BACKEND_DIR = Path(__file__).resolve().parents[1]
PREV_REV = "20261226_112"
CURR_REV = "20261227_113"


def _alembic_config(db_path: Path) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    return cfg


def _mindmap_payload(block_id: str, title: str) -> dict:
    return {
        "version": 1,
        "kind": "mindmap",
        "block_id": block_id,
        "title": title,
        "root": {"id": "n0", "label": title, "children": [{"id": "n1", "label": "核心要点"}]},
        "relations": [],
        "mermaid_source": f"mindmap\n  root(({title}))\n    核心要点",
        "max_depth": 2,
        "node_count": 2,
    }


def test_alembic_20261227_113_upgrade_downgrade_and_reupgrade_on_sqlite(tmp_path: Path):
    cfg = _alembic_config(tmp_path / "variants_rev113.sqlite")
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert CURR_REV in heads

    db_path = tmp_path / "variants_rev113.sqlite"
    command.upgrade(cfg, CURR_REV)

    eng = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        insp = inspect(eng)
        cols = {c["name"] for c in insp.get_columns("chat_messages")}
        assert {"variant_group_id", "variant_index", "is_active_variant"} <= cols
        indexes = {idx["name"] for idx in insp.get_indexes("chat_messages")}
        assert "ix_chat_messages_conv_variant_group" in indexes
    finally:
        eng.dispose()

    # Verify default values on inserted rows.
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO users (id, username, email, hashed_password) VALUES (1, 'v_user', 'v@example.test', 'h')"
        )
        conn.execute(
            "INSERT INTO chat_conversations (id, user_id, title) VALUES (1, 1, 'Variants test')"
        )
        conn.execute(
            "INSERT INTO chat_messages (id, conversation_id, role, content) VALUES (1, 1, 'assistant', 'hello')"
        )
        row = conn.execute(
            "SELECT variant_group_id, variant_index, is_active_variant FROM chat_messages WHERE id = 1"
        ).fetchone()
        assert row == (None, 1, 1)

    # Downgrade to 20261226_112 cleanly drops columns and index while preserving rows.
    command.downgrade(cfg, PREV_REV)
    eng2 = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        insp2 = inspect(eng2)
        cols2 = {c["name"] for c in insp2.get_columns("chat_messages")}
        assert "variant_group_id" not in cols2
        assert "variant_index" not in cols2
        assert "is_active_variant" not in cols2
        indexes2 = {idx["name"] for idx in insp2.get_indexes("chat_messages")}
        assert "ix_chat_messages_conv_variant_group" not in indexes2
    finally:
        eng2.dispose()

    with sqlite3.connect(db_path) as conn:
        preserved = conn.execute("SELECT content FROM chat_messages WHERE id = 1").fetchone()
        assert preserved == ("hello",)

    # Re-upgrade cleanly restores columns and index with safe defaults.
    command.upgrade(cfg, CURR_REV)
    eng3 = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        insp3 = inspect(eng3)
        cols3 = {c["name"] for c in insp3.get_columns("chat_messages")}
        assert {"variant_group_id", "variant_index", "is_active_variant"} <= cols3
        indexes3 = {idx["name"] for idx in insp3.get_indexes("chat_messages")}
        assert "ix_chat_messages_conv_variant_group" in indexes3
    finally:
        eng3.dispose()


@pytest_asyncio.fixture
async def variant_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "CHAT_QUESTION_SETS_ENABLED", True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'variants.sqlite').as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        owner = User(username="owner_v", email="owner_v@example.test", hashed_password="h")
        stranger = User(username="stranger_v", email="stranger_v@example.test", hashed_password="h")
        db.add_all([owner, stranger])
        await db.flush()
        conv = ChatConversation(user_id=owner.id, title="注意力机制讨论")
        db.add(conv)
        await db.flush()
        owner_id, stranger_id, conv_id = owner.id, stranger.id, conv.id

    app = FastAPI()
    app.include_router(conversations.router, prefix="/api/conversations")

    async def override_db():
        async with factory.begin() as db:
            yield db

    active_user = {"id": owner_id}
    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=active_user["id"])

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            yield SimpleNamespace(
                client=client,
                factory=factory,
                owner_id=owner_id,
                stranger_id=stranger_id,
                conv_id=conv_id,
                set_user=lambda uid: active_user.__setitem__("id", uid),
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_retry_preserves_variants_with_blocks_and_tools_and_supports_switching(variant_env):
    env = variant_env
    prompt = "请用思维导图梳理注意力机制的核心概念"

    # Turn 1: initial answer (will become Variant 1)
    t1 = ChatRequest(conversation_id=env.conv_id, message=prompt)
    await save_chat_progress(body=t1, user_id=env.owner_id, sessionmaker=env.factory)
    await save_chat_progress(
        body=t1,
        user_id=env.owner_id,
        content="第一版回答：缩放点积注意力与多头机制（v1_unique_token）",
        status="completed",
        sessionmaker=env.factory,
        timeline=[
            {"type": "tools", "call_ids": ["call-v1"]},
            {"type": "text", "text": "第一版回答：缩放点积注意力与多头机制（v1_unique_token）"},
        ],
        consulted={"materials": [{"id": 1, "title": "Transformer讲义"}], "notes": [], "memories": [], "web": []},
    )

    block1_id = str(uuid4())
    async with env.factory.begin() as db:
        a1 = await db.scalar(
            select(ChatMessage).where(
                ChatMessage.conversation_id == env.conv_id,
                ChatMessage.turn_id == str(t1.turn_id),
                ChatMessage.role == "assistant",
            )
        )
        assert a1 is not None
        a1_id = a1.id
        db.add(ChatUIBlock(
            user_id=env.owner_id,
            conversation_id=env.conv_id,
            source_message_id=a1_id,
            block_id=block1_id,
            version=1,
            payload=_mindmap_payload(block1_id, "注意力机制-第一版"),
        ))
        db.add(ChatToolCall(
            user_id=env.owner_id,
            conversation_id=env.conv_id,
            message_id=a1_id,
            turn_id=str(t1.turn_id),
            call_id="call-v1",
            round=1,
            call_index=0,
            tool_name="search_materials",
            args=json.dumps({"query": "注意力机制"}, ensure_ascii=False),
            status="completed",
            result_digest="命中讲义第 2 章",
        ))

    # Turn 2: same-question retry (creates Variant 2 while preserving Variant 1)
    t2 = ChatRequest(conversation_id=env.conv_id, message=prompt, replace_reply_id=a1_id)
    await save_chat_progress(body=t2, user_id=env.owner_id, sessionmaker=env.factory)

    # Attach tool call and UI block to staged assistant message A2 before completion.
    block2_id = str(uuid4())
    async with env.factory.begin() as db:
        a2_staged = await db.scalar(
            select(ChatMessage).where(
                ChatMessage.conversation_id == env.conv_id,
                ChatMessage.turn_id == str(t2.turn_id),
                ChatMessage.role == "assistant",
            )
        )
        assert a2_staged is not None
        a2_id = a2_staged.id
        db.add(ChatUIBlock(
            user_id=env.owner_id,
            conversation_id=env.conv_id,
            source_message_id=a2_id,
            block_id=block2_id,
            version=1,
            payload=_mindmap_payload(block2_id, "注意力机制-第二版"),
        ))
        db.add(ChatToolCall(
            user_id=env.owner_id,
            conversation_id=env.conv_id,
            message_id=a2_id,
            turn_id=str(t2.turn_id),
            call_id="call-v2",
            round=1,
            call_index=0,
            tool_name="search_materials",
            args=json.dumps({"query": "多头注意力"}, ensure_ascii=False),
            status="completed",
            result_digest="命中讲义第 3 章",
        ))

    await save_chat_progress(
        body=t2,
        user_id=env.owner_id,
        content="第二版回答：从 QKV 几何直觉理解多头注意力（v2_unique_token）",
        status="completed",
        sessionmaker=env.factory,
        timeline=[
            {"type": "tools", "call_ids": ["call-v2"]},
            {"type": "text", "text": "第二版回答：从 QKV 几何直觉理解多头注意力（v2_unique_token）"},
        ],
    )

    # Check DB state: old reply + blocks + tool calls preserved, old turn superseded.
    async with env.factory() as db:
        a1_row = await db.get(ChatMessage, a1_id)
        a2_row = await db.get(ChatMessage, a2_id)
        assert a1_row is not None and a2_row is not None
        assert a1_row.variant_group_id is not None
        assert a1_row.variant_group_id == a2_row.variant_group_id
        assert a1_row.variant_index == 1 and a1_row.is_active_variant is False
        assert a2_row.variant_index == 2 and a2_row.is_active_variant is True
        group_id = a1_row.variant_group_id

        old_turn = await db.get(ChatTurn, str(t1.turn_id))
        assert old_turn is not None and old_turn.status == "superseded"

        blocks = (await db.scalars(
            select(ChatUIBlock).where(ChatUIBlock.conversation_id == env.conv_id)
        )).all()
        assert {b.source_message_id for b in blocks} == {a1_id, a2_id}

        tools = (await db.scalars(
            select(ChatToolCall).where(ChatToolCall.conversation_id == env.conv_id)
        )).all()
        assert {c.message_id for c in tools} == {a1_id, a2_id}

    # GET /conversations/{id}: only active messages in main stream, plus 2 hydrated variants.
    resp = await env.client.get(f"/api/conversations/{env.conv_id}")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total_messages"] == 2
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    active_msg = data["messages"][1]
    assert active_msg["id"] == a2_id
    assert active_msg["variant_group_id"] == group_id
    assert active_msg["variant_index"] == 2
    assert active_msg["ui_blocks"][0]["title"] == "注意力机制-第二版"
    assert len(active_msg["variants"]) == 2

    v1, v2 = active_msg["variants"]
    assert v1["id"] == a1_id
    assert v1["variant_index"] == 1
    assert v1["is_active"] is False
    assert "v1_unique_token" in v1["content"]
    assert v1["ui_blocks"][0]["title"] == "注意力机制-第一版"
    assert v1["process"][0]["call_id"] == "call-v1"
    assert v1["timeline"] is not None
    assert v1["consulted"]["materials"][0]["title"] == "Transformer讲义"

    assert v2["id"] == a2_id
    assert v2["variant_index"] == 2
    assert v2["is_active"] is True
    assert "v2_unique_token" in v2["content"]
    assert v2["ui_blocks"][0]["title"] == "注意力机制-第二版"
    assert v2["process"][0]["call_id"] == "call-v2"

    # Search ignores inactive variant token and matches active variant token.
    search_v1 = await env.client.get("/api/conversations", params={"search": "v1_unique_token"})
    assert search_v1.status_code == 200
    assert search_v1.json() == []
    search_v2 = await env.client.get("/api/conversations", params={"search": "v2_unique_token"})
    assert search_v2.status_code == 200
    assert [c["id"] for c in search_v2.json()] == [env.conv_id]

    # Owner check: stranger cannot select variant (404).
    env.set_user(env.stranger_id)
    forbidden = await env.client.post(f"/api/conversations/{env.conv_id}/messages/{a1_id}/select-variant")
    assert forbidden.status_code == 404
    env.set_user(env.owner_id)

    # Validation: user message returns 400; missing message returns 404.
    user_msg_id = data["messages"][0]["id"]
    bad_role = await env.client.post(f"/api/conversations/{env.conv_id}/messages/{user_msg_id}/select-variant")
    assert bad_role.status_code == 400
    missing_msg = await env.client.post(f"/api/conversations/{env.conv_id}/messages/999999/select-variant")
    assert missing_msg.status_code == 404

    # Switch active variant back to Variant 1.
    switch_resp = await env.client.post(f"/api/conversations/{env.conv_id}/messages/{a1_id}/select-variant")
    assert switch_resp.status_code == 200, switch_resp.text
    assert switch_resp.json() == {
        "ok": True,
        "active_message_id": a1_id,
        "variant_group_id": group_id,
        "variant_index": 1,
    }

    # Subsequent GET returns Variant 1 as active with its full mindmap and tool trace.
    after_switch = (await env.client.get(f"/api/conversations/{env.conv_id}")).json()
    assert after_switch["total_messages"] == 2
    assert [m["role"] for m in after_switch["messages"]] == ["user", "assistant"]
    assert after_switch["messages"][1]["id"] == a1_id
    assert after_switch["messages"][1]["variant_index"] == 1
    assert after_switch["messages"][1]["ui_blocks"][0]["title"] == "注意力机制-第一版"
    assert after_switch["messages"][1]["process"][0]["call_id"] == "call-v1"
    assert [v["is_active"] for v in after_switch["messages"][1]["variants"]] == [True, False]

    # Forking copies ONLY the currently active variant (v1), not hidden v2.
    fork_resp = await env.client.post(f"/api/conversations/{env.conv_id}/fork", json={"title": "保留第一版分支"})
    assert fork_resp.status_code == 200, fork_resp.text
    fork_id = fork_resp.json()["id"]
    fork_detail = (await env.client.get(f"/api/conversations/{fork_id}")).json()
    assert fork_detail["total_messages"] == 2
    assert len(fork_detail["messages"]) == 2
    assert "v1_unique_token" in fork_detail["messages"][1]["content"]
    assert "variants" not in fork_detail["messages"][1]
    assert fork_detail["messages"][1]["ui_blocks"][0]["title"] == "注意力机制-第一版"

    # Regenerating a 3rd time while Variant 1 is active creates Variant 3 in the same group.
    t3 = ChatRequest(conversation_id=env.conv_id, message=prompt, replace_reply_id=a1_id)
    await save_chat_progress(body=t3, user_id=env.owner_id, sessionmaker=env.factory)
    await save_chat_progress(
        body=t3,
        user_id=env.owner_id,
        content="第三版回答：类比查字典讲清楚注意力权重",
        status="completed",
        sessionmaker=env.factory,
    )
    after_v3 = (await env.client.get(f"/api/conversations/{env.conv_id}")).json()
    assert after_v3["total_messages"] == 2
    assert after_v3["messages"][1]["variant_group_id"] == group_id
    assert after_v3["messages"][1]["variant_index"] == 3
    assert [v["variant_index"] for v in after_v3["messages"][1]["variants"]] == [1, 2, 3]
    assert [v["is_active"] for v in after_v3["messages"][1]["variants"]] == [False, False, True]

    # Editing the prompt replaces the entire old variant group cleanly.
    a3_id = after_v3["messages"][1]["id"]
    t_edit = ChatRequest(conversation_id=env.conv_id, message="改问：什么是位置编码？", replace_reply_id=a3_id)
    await save_chat_progress(body=t_edit, user_id=env.owner_id, sessionmaker=env.factory)
    await save_chat_progress(
        body=t_edit,
        user_id=env.owner_id,
        content="位置编码用于注入序列顺序信息。",
        status="completed",
        sessionmaker=env.factory,
    )
    after_edit = (await env.client.get(f"/api/conversations/{env.conv_id}")).json()
    assert after_edit["total_messages"] == 2
    assert [m["content"] for m in after_edit["messages"]] == ["改问：什么是位置编码？", "位置编码用于注入序列顺序信息。"]
    assert "variants" not in after_edit["messages"][1]
    async with env.factory() as db:
        remaining = (await db.scalars(
            select(ChatMessage).where(ChatMessage.conversation_id == env.conv_id).order_by(ChatMessage.id)
        )).all()
        assert len(remaining) == 2
