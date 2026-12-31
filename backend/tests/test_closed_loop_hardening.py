"""Tests for closed-loop hardening:
1. Progressive disclosure prompt alignment + on-demand load_tools guidelines.
2. Directive style/habit & multi-clause merged memory recall reinforcement.
3. New user default UnderstandingPreference initialization (preserving opt-out).
4. Tool review fast recovery (2 consecutive ok calls) & AI model-switch demotion reset.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.codecs.base import ToolCallAssembler
from app.ai.codecs.chat_completions import ChatCompletionsCodec
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.config import settings
from app.database import Base, _configure_sqlite_connection
from app.models.ai_settings import AIProviderSetting
from app.models.chat import ChatConversation, ChatMessage, ChatToolCall, ChatTurn
from app.models.memory import UserMemory
from app.models.understanding import UnderstandingPreference
from app.models.user import User
from app.services.coach_tool_review_service import (
    clear_tool_review_cache,
    compute_tool_review_from_rows,
    refresh_user_tool_review,
)
from app.services.memory_recall_service import reinforce_previous_recall
from app.services.memory_source_service import memory_document
from app.services.teaching_policy_service import resolve_policy_tool_modules
from app.services.tool_registry import (
    build_progressive_tool_surface,
    coach_tools_for_skill,
)
from app.services.understanding_runtime import ensure_default_understanding_preferences
from app.utils.utc import utc_now_db

NOW = datetime(2026, 12, 19, 12, 0, 0)


class _FakeProvider:
    def __init__(self) -> None:
        self.codec = ChatCompletionsCodec()
        self.model = "gpt-4o-mini"
        self.base_url = "https://api.example.invalid/v1"
        self.model_profile = resolve_profile("openai", "gpt-4o-mini")
        self.last_response_truncated = False

    def supports_tool_calling(self) -> bool:
        return True


def test_progressive_disclosure_policy_modules_exclude_deferred_tools():
    all_tools = coach_tools_for_skill(None)
    surface = build_progressive_tool_surface(all_tools, message="讲一下什么是递归")
    assert "get_anchor_case" in surface.deferred_tools
    assert "prepare_roadmap_changes" in surface.deferred_tools
    initial_modules = set(resolve_policy_tool_modules(surface.initial_tools))
    assert "anchor_case" not in initial_modules
    assert "roadmap_draft" not in initial_modules


@pytest.mark.asyncio
async def test_load_tools_returns_on_demand_tool_guidelines():
    all_tools = coach_tools_for_skill(None)
    surface = build_progressive_tool_surface(all_tools, message="讲一下什么是递归")
    assert "get_anchor_case" in surface.deferred_tools

    seen_calls = 0
    records: list[dict] = []

    async def fake_transport(_provider, codec, body):
        nonlocal seen_calls
        seen_calls += 1
        if seen_calls == 1:
            raw_chunks = [
                {
                    "choices": [{
                        "delta": {"tool_calls": [{
                            "index": 0, "id": "call_load_anchor", "type": "function",
                            "function": {
                                "name": "load_tools",
                                "arguments": json.dumps({"names": ["get_anchor_case"]}),
                            },
                        }]},
                        "finish_reason": None,
                    }]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        else:
            raw_chunks = [
                {"choices": [{"delta": {"content": "已按需加载主线演进案例工具。"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
        assembler = ToolCallAssembler()
        for chunk in raw_chunks:
            for ev in assembler.accept(codec.parse_event(chunk)):
                yield ev

    async def fake_execute(name, validated, **_kwargs):
        return {"ok": True}

    chunks: list = []
    async for chunk in run_turn(
        provider=_FakeProvider(),
        messages=[{"role": "user", "content": "帮我看看主线演进案例"}],
        system_prompt="你是学习教练",
        user_id=1,
        enabled_tools=dict(surface.initial_tools),
        deferred_tools=dict(surface.deferred_tools),
        max_rounds=4,
        execute=fake_execute,
        records=records,
        stream_transport=fake_transport,
    ):
        chunks.append(chunk)

    assert records and records[0]["tool_name"] == "load_tools"
    payload = json.loads(records[0]["result_text"])
    assert "get_anchor_case" in payload["loaded"]
    assert "tool_guidelines" in payload
    assert "anchor_case" in payload["tool_guidelines"]
    assert "主线演进案例" in payload["tool_guidelines"]["anchor_case"]


@pytest.mark.asyncio
async def test_directive_style_and_multiclause_memory_reinforcement(monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_RECALL_DECAY_ENABLED", True)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with sessions() as db:
            user = User(username="style_u", email="style@eval.invalid", hashed_password="x")
            db.add(user)
            await db.flush()
            conv = ChatConversation(user_id=user.id, title="style")
            style_mem = UserMemory(
                user_id=user.id,
                memory_key="coaching_approach",
                memory_value="希望苏格拉底式追问自然融入普通对话，而不是作为孤立模式切换。",
                category="style",
                review_status="confirmed",
                status="active",
                created_at=NOW - timedelta(days=10),
                last_seen_at=NOW - timedelta(days=10),
            )
            merged_pref = UserMemory(
                user_id=user.id,
                memory_key="learning_notes",
                memory_value=(
                    "推导线性代数前先看几何直觉。理解资产与负债的判断时，尤其倾向借助现实案例；"
                    "学习缓存机制时喜欢对比延迟指标。"
                ),
                category="preference",
                review_status="confirmed",
                status="active",
                created_at=NOW - timedelta(days=10),
                last_seen_at=NOW - timedelta(days=10),
            )
            db.add_all([conv, style_mem, merged_pref])
            await db.flush()
            src_style = f"memory:{style_mem.id}"
            src_merged = f"memory:{merged_pref.id}"
            db.add(ChatTurn(
                id="prev-1",
                user_id=user.id,
                conversation_id=conv.id,
                request_hash="h1",
                status="completed",
                updated_at=NOW - timedelta(minutes=5),
                context_diagnostics=json.dumps({"decisions": [
                    {"source": src_style, "version": memory_document(style_mem).version, "reason": "selected"},
                    {"source": src_merged, "version": memory_document(merged_pref).version, "reason": "selected"},
                ]}),
            ))
            db.add(ChatMessage(
                conversation_id=conv.id,
                turn_id="prev-1",
                role="assistant",
                status="completed",
                content=(
                    "我们先看一个生活里的现实案例来判断资产与负债：假如你贷款买了一套自己住的房子，"
                    "每个月需要往外掏月供，从现金流角度你会先把它归在哪一边？"
                ),
            ))
            await db.commit()

            reinforced = await reinforce_previous_recall(db, user.id, conv.id, "next-1", "明白了，继续讲", now=NOW)
            await db.commit()
            await db.refresh(style_mem)
            await db.refresh(merged_pref)

            assert src_style in reinforced
            assert src_merged in reinforced
            assert style_mem.recall_count == 1
            assert merged_pref.recall_count == 1

            # Follow-up correction must still block reinforcement for style memories too.
            db.add(ChatTurn(
                id="prev-2",
                user_id=user.id,
                conversation_id=conv.id,
                request_hash="h2",
                status="completed",
                updated_at=NOW - timedelta(minutes=1),
                context_diagnostics=json.dumps({"decisions": [
                    {"source": src_style, "version": memory_document(style_mem).version, "reason": "selected"},
                ]}),
            ))
            db.add(ChatMessage(
                conversation_id=conv.id,
                turn_id="prev-2",
                role="assistant",
                status="completed",
                content="这是一个完整的超过四十个字的引导式讲解回复，用来验证用户纠正时不会触发召回强化。",
            ))
            await db.commit()
            blocked = await reinforce_previous_recall(
                db, user.id, conv.id, "next-2", "不对，我不喜欢这样问", now=NOW + timedelta(minutes=1)
            )
            await db.commit()
            await db.refresh(style_mem)
            assert blocked == []
            assert style_mem.recall_count == 1

            # Unrelated reply must still NOT reinforce a multi-clause preference memory.
            db.add(ChatTurn(
                id="prev-3",
                user_id=user.id,
                conversation_id=conv.id,
                request_hash="h3",
                status="completed",
                updated_at=NOW + timedelta(minutes=2),
                context_diagnostics=json.dumps({"decisions": [
                    {"source": src_merged, "version": memory_document(merged_pref).version, "reason": "selected"},
                ]}),
            ))
            db.add(ChatMessage(
                conversation_id=conv.id,
                turn_id="prev-3",
                role="assistant",
                status="completed",
                content="今天北京的天气风很大，出门记得添一件外套，晚上气温还会继续下降。",
            ))
            await db.commit()
            unrelated = await reinforce_previous_recall(
                db, user.id, conv.id, "next-3", "好的知道了", now=NOW + timedelta(minutes=3)
            )
            await db.commit()
            await db.refresh(merged_pref)
            assert unrelated == []
            assert merged_pref.recall_count == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_default_understanding_preferences_opt_in_and_preserve_opt_out():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with sessions() as db:
            user = User(username="new_u", email="new@eval.invalid", hashed_password="x")
            db.add(user)
            await db.flush()

            pref = await ensure_default_understanding_preferences(db, user.id)
            assert pref.analysis_enabled is True
            assert pref.consume_enabled is True
            assert pref.graph_enabled is False

            # Explicit user opt-out must be preserved on subsequent calls.
            pref.analysis_enabled = False
            pref.consume_enabled = False
            await db.flush()
            pref_again = await ensure_default_understanding_preferences(db, user.id)
            assert pref_again.analysis_enabled is False
            assert pref_again.consume_enabled is False
    finally:
        await engine.dispose()


def test_tool_review_fast_recovery_and_model_switch_demotion_reset():
    # 3 old errors + 2 consecutive recent successes => fast recovery lifts demotion
    rows_recovered = [
        ("web_search", "ok", "{}", NOW - timedelta(minutes=10)),
        ("web_search", "ok", "{}", NOW - timedelta(minutes=30)),
        ("web_search", "error", "{}", NOW - timedelta(days=3)),
        ("web_search", "error", "{}", NOW - timedelta(days=4)),
        ("web_search", "error", "{}", NOW - timedelta(days=5)),
    ]
    snap_recovered = compute_tool_review_from_rows(7, rows_recovered, now=NOW)
    assert "web_search" not in snap_recovered.demoted_tools
    assert "web_search" in snap_recovered.hot_tools

    # Only 1 recent ok after 3 errors => still demoted
    rows_still_bad = [
        ("web_search", "ok", "{}", NOW - timedelta(minutes=10)),
        ("web_search", "error", "{}", NOW - timedelta(hours=2)),
        ("web_search", "error", "{}", NOW - timedelta(hours=3)),
        ("web_search", "error", "{}", NOW - timedelta(hours=4)),
    ]
    snap_still_bad = compute_tool_review_from_rows(7, rows_still_bad, now=NOW)
    assert "web_search" in snap_still_bad.demoted_tools

    # Model switch at NOW - 1h resets pre-switch errors while preserving usage habits
    rows_with_switch = [
        ("get_review_queue", "ok", "{}", NOW - timedelta(days=1)),
        ("get_review_queue", "ok", "{}", NOW - timedelta(days=2)),
        ("get_review_queue", "ok", "{}", NOW - timedelta(days=3)),
        ("web_search", "error", "{}", NOW - timedelta(hours=3)),
        ("web_search", "error", "{}", NOW - timedelta(hours=4)),
        ("web_search", "error", "{}", NOW - timedelta(hours=5)),
    ]
    snap_after_switch = compute_tool_review_from_rows(
        7, rows_with_switch, now=NOW, demotion_cutoff=NOW - timedelta(hours=1)
    )
    assert "web_search" not in snap_after_switch.demoted_tools
    assert snap_after_switch.hot_tools[0] == "get_review_queue"


@pytest.mark.asyncio
async def test_refresh_user_tool_review_uses_active_provider_updated_at(tmp_path):
    clear_tool_review_cache()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'switch_review.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        now = utc_now_db()
        async with factory.begin() as db:
            db.add(User(id=1, username="switcher", email="sw@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(ChatConversation(id=1, user_id=1, title="Test"))
            db.add(AIProviderSetting(
                user_id=1,
                provider_name="openai",
                display_name="OpenAI",
                model="gpt-5",
                is_active=True,
                enabled=True,
                updated_at=now - timedelta(minutes=10),
            ))
            await db.flush()
            # 3 old errors before model switch should be forgiven
            db.add_all([
                ChatToolCall(
                    user_id=1, conversation_id=1, turn_id="t1", call_id=f"e{i}",
                    round=1, call_index=i, tool_name="web_search",
                    args="{}", status="error", created_at=now - timedelta(hours=i + 1),
                )
                for i in range(3)
            ])
        async with factory() as db:
            snap = await refresh_user_tool_review(db, 1, now=now)
            assert "web_search" not in snap.demoted_tools
    finally:
        clear_tool_review_cache()
        await engine.dispose()
