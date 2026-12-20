"""Tests for Progressive Disclosure (load_tools / load_skill) and Coach Daily Tool Self-Review."""
from __future__ import annotations

from datetime import timedelta
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.codecs.base import ToolCallAssembler
from app.ai.codecs.chat_completions import ChatCompletionsCodec
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.database import Base, _configure_sqlite_connection
from app.models.chat import ChatConversation, ChatToolCall
from app.models.user import User
from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher
from app.services.coach_tool_review_service import (
    DEFAULT_DYNAMIC_HOT_TOOLS,
    clear_tool_review_cache,
    compute_tool_review_from_rows,
    get_user_tool_review,
    run_daily_coach_tool_review_cycle,
)
from app.services.tool_registry import (
    CORE_HOT_TOOLS,
    PROGRESSIVE_DISCLOSURE_MAX_INITIAL,
    build_progressive_tool_surface,
    coach_tools_for_skill,
)
from app.utils.utc import utc_now_db


class _FakeProvider:
    def __init__(self) -> None:
        self.codec = ChatCompletionsCodec()
        self.model = "gpt-4o-mini"
        self.base_url = "https://api.example.invalid/v1"
        self.model_profile = resolve_profile("openai", "gpt-4o-mini")
        self.last_response_truncated = False

    def supports_tool_calling(self) -> bool:
        return True


def test_progressive_surface_caps_initial_tools_and_preserves_policy_boundary():
    all_tools = coach_tools_for_skill(None)
    assert len(all_tools) >= 40

    surface = build_progressive_tool_surface(
        all_tools,
        hot_tool_names=("get_review_queue", "search_wrong_questions", "create_review_cards"),
        demoted_tool_names=frozenset({"web_search"}),
        preferred_skill_ids=("compare", "interactive_card"),
        message="帮我整理一下概念",
    )

    assert len(surface.initial_tools) <= PROGRESSIVE_DISCLOSURE_MAX_INITIAL
    assert "load_tools" in surface.initial_tools
    assert "load_skill" in surface.initial_tools
    for core in CORE_HOT_TOOLS:
        assert core in surface.initial_tools
    # User's daily hot tools promoted; demoted tool excluded from initial hot pool
    assert "get_review_queue" in surface.initial_tools
    assert "web_search" not in surface.initial_tools
    assert "web_search" in surface.deferred_tools
    # Skill catalog ranks preferred skills first
    skill_desc = surface.initial_tools["load_skill"].description
    assert skill_desc.index("compare(") < skill_desc.index("interactive_card(")
    # Never leaks tools not in all_enabled_tools
    assert set(surface.deferred_tools).issubset(set(all_tools))


def test_progressive_surface_small_toolset_skips_load_tools_and_empty_stays_empty():
    empty = build_progressive_tool_surface({})
    assert empty.initial_tools == {}
    assert empty.deferred_tools == {}
    assert empty.loadable_skill_ids == frozenset()

    small = {k: v for k, v in list(coach_tools_for_skill(None).items())[:4]}
    surface = build_progressive_tool_surface(small, allow_skill_loading=False)
    assert set(surface.initial_tools) == set(small)
    assert surface.deferred_tools == {}
    assert "load_tools" not in surface.initial_tools
    assert "load_skill" not in surface.initial_tools


@pytest.mark.asyncio
async def test_run_turn_dynamically_mounts_deferred_tool_and_blocks_unauthorized_escalation():
    all_tools = coach_tools_for_skill(None)
    # Deliberately omit prepare_roadmap_changes to verify zero privilege escalation
    authorized_base = {k: v for k, v in all_tools.items() if k != "prepare_roadmap_changes"}
    surface = build_progressive_tool_surface(authorized_base, message="普通问题")
    assert "get_study_stats" in surface.deferred_tools
    assert "get_study_stats" not in surface.initial_tools

    seen_declared: list[list[str]] = []
    executed: list[tuple[str, dict]] = []

    async def fake_transport(provider, codec, body):
        declared_names = [t["function"]["name"] for t in body.get("tools", [])]
        seen_declared.append(declared_names)
        round_idx = len(seen_declared)
        if round_idx == 1:
            # Round 1: ask to load an allowed deferred tool AND an unauthorized tool
            args = json.dumps({"names": ["get_study_stats", "prepare_roadmap_changes"]})
            raw_chunks = [
                {
                    "choices": [{
                        "delta": {"tool_calls": [{
                            "index": 0, "id": "call_load_1", "type": "function",
                            "function": {"name": "load_tools", "arguments": args},
                        }]},
                        "finish_reason": None,
                    }]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        elif round_idx == 2:
            # Round 2: get_study_stats MUST now be declared, prepare_roadmap_changes MUST NOT
            assert "get_study_stats" in declared_names
            assert "prepare_roadmap_changes" not in declared_names
            raw_chunks = [
                {
                    "choices": [{
                        "delta": {"tool_calls": [{
                            "index": 0, "id": "call_stats_2", "type": "function",
                            "function": {"name": "get_study_stats", "arguments": "{}"},
                        }]},
                        "finish_reason": None,
                    }]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        else:
            raw_chunks = [
                {"choices": [{"delta": {"content": "最近 7 天共专注 120 分钟。"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
        assembler = ToolCallAssembler()
        for chunk in raw_chunks:
            for ev in assembler.accept(codec.parse_event(chunk)):
                yield ev

    async def fake_execute(name: str, args: dict, **_kwargs):
        executed.append((name, args))
        return {"days": 7, "focus_minutes": 120}

    records: list[dict] = []
    chunks = [
        item async for item in run_turn(
            provider=_FakeProvider(),
            messages=[{"role": "user", "content": "帮我看看最近学习统计"}],
            system_prompt="你是学习教练",
            user_id=7,
            execute=fake_execute,
            enabled_tools=surface.initial_tools,
            deferred_tools=surface.deferred_tools,
            stream_transport=fake_transport,
            records=records,
        )
    ]

    text = "".join(c for c in chunks if isinstance(c, str))
    assert "120 分钟" in text
    assert len(seen_declared[0]) <= PROGRESSIVE_DISCLOSURE_MAX_INITIAL
    assert "get_study_stats" not in seen_declared[0]
    assert "get_study_stats" in seen_declared[1]
    assert "prepare_roadmap_changes" not in seen_declared[1]
    assert [name for name, _ in executed] == ["get_study_stats"]

    load_rec = next(r for r in records if r["tool_name"] == "load_tools")
    load_payload = json.loads(load_rec["result_text"])
    assert load_payload["loaded"] == ["get_study_stats"]
    assert load_payload["unavailable"] == ["prepare_roadmap_changes"]


@pytest.mark.asyncio
async def test_load_skill_returns_interactive_card_spec_verbatim_and_respects_exclusions():
    all_tools = coach_tools_for_skill(None)
    surface = build_progressive_tool_surface(all_tools, message="讲一下毛利率和净利润")
    dispatch = build_coach_tool_dispatcher(
        user_id=1,
        conversation_id=10,
        turn_id="turn-skill-1",
        selected_skill=None,
        search_settings={},
        search_allowed=False,
        enabled_tools=surface.all_authorized_tools,
        loadable_skill_ids=surface.loadable_skill_ids,
    )

    loaded = await dispatch("load_skill", {"skill_id": "interactive_card"})
    assert loaded["status"] == "loaded"
    assert loaded["skill_id"] == "interactive_card"
    assert "visual-html" in loaded["instructions"]
    assert "--mx-green" in loaded["instructions"]
    assert "interactive_card" in BUILTIN_CHAT_SKILLS

    # Verify excluded skill cannot be loaded
    restricted_surface = build_progressive_tool_surface(
        all_tools,
        excluded_skill_ids=frozenset({"interactive_card"}),
        message="不要图，纯文字解释",
    )
    restricted_dispatch = build_coach_tool_dispatcher(
        user_id=1,
        conversation_id=10,
        turn_id="turn-skill-2",
        selected_skill=None,
        search_settings={},
        search_allowed=False,
        enabled_tools=restricted_surface.all_authorized_tools,
        loadable_skill_ids=restricted_surface.loadable_skill_ids,
    )
    blocked = await restricted_dispatch("load_skill", {"skill_id": "interactive_card"})
    assert blocked["status"] == "unavailable"
    assert blocked["error"] == "skill_unavailable"


def test_tool_review_scoring_ranks_frequent_reliable_tools_and_demotes_flaky_ones():
    now = utc_now_db()
    rows = [
        # Frequent recent reliable tool -> #1
        ("get_review_queue", "ok", "{}", now - timedelta(hours=2)),
        ("get_review_queue", "ok", "{}", now - timedelta(days=1)),
        ("get_review_queue", "ok", "{}", now - timedelta(days=2)),
        # Moderate recent reliable tool -> #2
        ("search_wrong_questions", "ok", "{}", now - timedelta(hours=6)),
        ("search_wrong_questions", "ok", "{}", now - timedelta(days=1)),
        # Old successful tool (decayed lower than recent)
        ("get_study_stats", "ok", "{}", now - timedelta(days=12)),
        # High failure rate tool (3 errors out of 4) -> demoted!
        ("web_search", "error", "{}", now - timedelta(hours=1)),
        ("web_search", "error", "{}", now - timedelta(hours=2)),
        ("web_search", "error", "{}", now - timedelta(hours=3)),
        ("web_search", "ok", "{}", now - timedelta(hours=4)),
        # Skill usage tracking
        ("load_skill", "ok", json.dumps({"skill_id": "feynman"}), now - timedelta(hours=1)),
        ("load_skill", "ok", json.dumps({"skill_id": "feynman"}), now - timedelta(hours=5)),
        ("load_skill", "ok", json.dumps({"skill_id": "interactive_card"}), now - timedelta(hours=2)),
        # Meta / core tools ignored from dynamic hot ranking
        ("load_tools", "ok", "{}", now - timedelta(minutes=10)),
        ("search_materials", "ok", "{}", now - timedelta(minutes=5)),
    ]

    snap = compute_tool_review_from_rows(42, rows, now=now)
    assert snap.hot_tools[0] == "get_review_queue"
    assert snap.hot_tools[1] == "search_wrong_questions"
    assert "web_search" in snap.demoted_tools
    assert "web_search" not in snap.hot_tools
    assert "load_tools" not in snap.hot_tools
    assert "search_materials" not in snap.hot_tools
    assert snap.ranked_skills[0] == "feynman"
    assert snap.ranked_skills[1] == "interactive_card"


def test_tool_review_cold_start_uses_balanced_defaults():
    snap = compute_tool_review_from_rows(99, [])
    assert snap.hot_tools[: len(DEFAULT_DYNAMIC_HOT_TOOLS)] == DEFAULT_DYNAMIC_HOT_TOOLS
    assert snap.demoted_tools == frozenset()
    assert snap.ranked_skills[0] == "interactive_card"


@pytest.mark.asyncio
async def test_daily_coach_tool_review_cycle_populates_cache_from_db(tmp_path):
    clear_tool_review_cache()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'tool_review.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        now = utc_now_db()
        async with factory.begin() as db:
            db.add(User(id=1, username="learner", email="l@test.invalid", hashed_password="x"))
            await db.flush()
            conv = ChatConversation(id=1, user_id=1, title="Test")
            db.add(conv)
            await db.flush()
            db.add_all([
                ChatToolCall(
                    user_id=1, conversation_id=1, turn_id="t1", call_id=f"c{i}",
                    round=1, call_index=i, tool_name="trace_concept_graph",
                    args="{}", status="ok", created_at=now - timedelta(hours=i + 1),
                )
                for i in range(4)
            ])
            db.add(ChatToolCall(
                user_id=1, conversation_id=1, turn_id="t2", call_id="cs1",
                round=1, call_index=0, tool_name="load_skill",
                args=json.dumps({"skill_id": "interactive_card"}),
                status="ok", created_at=now - timedelta(minutes=30),
            ))

        summary = await run_daily_coach_tool_review_cycle(factory, now=now, force=True)
        assert summary["users_reviewed"] == 1
        assert summary["demoted_total"] == 0

        # Cached snapshot is returned immediately without hitting DB again
        cached = await get_user_tool_review(None, 1)
        assert cached.hot_tools[0] == "trace_concept_graph"
        assert cached.ranked_skills[0] == "interactive_card"
    finally:
        clear_tool_review_cache()
        await engine.dispose()


@pytest.mark.asyncio
async def test_meta_load_tools_compensates_round_budget_and_hides_when_empty():
    all_tools = coach_tools_for_skill(None)
    small_deferred = {"get_study_stats": all_tools["get_study_stats"]}
    surface = build_progressive_tool_surface(
        {
            "search_materials": all_tools["search_materials"],
            "read_material": all_tools["read_material"],
            "get_study_stats": all_tools["get_study_stats"],
        },
        max_initial_tools=2,
        allow_skill_loading=False,
    )
    assert "get_study_stats" in surface.deferred_tools
    deferred_only = {"get_study_stats": surface.deferred_tools["get_study_stats"]}

    seen_declared: list[list[str]] = []
    executed: list[str] = []

    async def fake_transport(_provider, codec, body):
        seen_declared.append([t["function"]["name"] for t in body.get("tools") or []])
        turn = len(seen_declared)
        if turn == 1:
            raw_chunks = [
                {
                    "choices": [{
                        "delta": {"tool_calls": [{
                            "index": 0, "id": "call_load", "type": "function",
                            "function": {"name": "load_tools", "arguments": json.dumps({"names": ["get_study_stats"]})},
                        }]},
                        "finish_reason": None,
                    }]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        elif turn == 2:
            raw_chunks = [
                {
                    "choices": [{
                        "delta": {"tool_calls": [{
                            "index": 0, "id": "call_stats", "type": "function",
                            "function": {"name": "get_study_stats", "arguments": "{}"},
                        }]},
                        "finish_reason": None,
                    }]
                },
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
        else:
            raw_chunks = [
                {"choices": [{"delta": {"content": "已完成统计查询。"}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            ]
        assembler = ToolCallAssembler()
        for chunk in raw_chunks:
            for ev in assembler.accept(codec.parse_event(chunk)):
                yield ev

    async def fake_execute(name: str, _args: dict, **_kwargs):
        executed.append(name)
        return {"days": 7, "focus_minutes": 90}

    # max_rounds=2: Round 1 is meta load_tools (compensated), so Round 2 business tool
    # still gets its normal synthesis turn on Round 3 without hitting max_rounds early.
    events = [
        item async for item in run_turn(
            provider=_FakeProvider(),
            messages=[{"role": "user", "content": "看统计"}],
            system_prompt="你是学习教练",
            user_id=7,
            execute=fake_execute,
            enabled_tools=surface.initial_tools,
            deferred_tools=deferred_only,
            max_rounds=2,
            stream_transport=fake_transport,
        )
    ]

    assert "已完成统计查询" in "".join(c for c in events if isinstance(c, str))
    assert not any(isinstance(ev, dict) and ev.get("type") == "loop_stopped" for ev in events)
    assert "load_tools" in seen_declared[0]
    assert "get_study_stats" in seen_declared[1]
    assert "load_tools" not in seen_declared[1]
    assert executed == ["get_study_stats"]


def test_chat_request_caps_image_data_count():
    from pydantic import ValidationError
    from app.routers.chat import ChatRequest

    ok = ChatRequest(message="看看图片", image_data=["abc"] * 10)
    assert len(ok.image_data or []) == 10
    with pytest.raises(ValidationError):
        ChatRequest(message="太多图片", image_data=["abc"] * 11)
