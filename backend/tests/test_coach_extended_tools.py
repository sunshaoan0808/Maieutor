"""Tests for Track C: Expanded Coach Tool Ecosystem (5 new tools)."""
from __future__ import annotations

from datetime import timedelta
import json
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app import database
from app.ai.codecs import ChatCompletionsCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import _digest_result, run_turn
from app.config import settings
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.concept import Concept, ConceptEdge
from app.models.goal import Goal, Task
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.material import Chapter, Material
from app.models.pomodoro import Pomodoro
from app.models.user import User
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher
from app.services.coach_drafts import create_action_draft, decide_action_draft
from app.services.coach_extended_tools import execute_start_pomodoro_tool
from app.services.roadmap_skill_tools import read_learning_roadmap
from app.services.tool_registry import (
    COACH_DRAFT_TOOLS,
    COACH_READ_TOOLS,
    build_progressive_tool_surface,
    coach_tools_for_skill,
)
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def db_ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "KNOWLEDGE_V2_ENABLED", False)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'extended_tools.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_maker", factory)

    async with factory() as db:
        owner = User(username="owner-ext", email="owner-ext@example.test", hashed_password="x")
        outsider = User(username="outsider-ext", email="outsider-ext@example.test", hashed_password="x")
        db.add_all([owner, outsider])
        await db.flush()

        conv = ChatConversation(user_id=owner.id, title="扩展工具测试")
        db.add(conv)
        await db.flush()
        turn_id = str(uuid4())
        db.add(ChatMessage(conversation_id=conv.id, turn_id=turn_id, role="user", content="测试请求"))
        assistant_msg = ChatMessage(
            conversation_id=conv.id,
            turn_id=turn_id,
            role="assistant",
            content="",
            status="streaming",
        )
        db.add(assistant_msg)

        owner_mat = Material(
            user_id=owner.id,
            title="上下文工程讲义",
            file_type="markdown",
            content="# 第一章\n正文",
        )
        outsider_mat = Material(
            user_id=outsider.id,
            title="他人资料",
            file_type="markdown",
            content="# 他人内容",
        )
        db.add_all([owner_mat, outsider_mat])
        await db.flush()

        owner_ch = Chapter(material_id=owner_mat.id, title="第一章", order_index=1, content="内容")
        outsider_ch = Chapter(material_id=outsider_mat.id, title="他人章", order_index=1, content="内容")
        db.add_all([owner_ch, outsider_ch])

        owner_goal = Goal(user_id=owner.id, title="掌握上下文工程", status="active")
        outsider_goal = Goal(user_id=outsider.id, title="他人目标", status="active")
        db.add_all([owner_goal, outsider_goal])
        await db.flush()

        owner_task = Task(
            goal_id=owner_goal.id,
            title="精读第1章并整理要点",
            status="pending",
            task_type="learn",
        )
        outsider_task = Task(
            goal_id=outsider_goal.id,
            title="他人任务",
            status="pending",
            task_type="learn",
        )
        db.add_all([owner_task, outsider_task])
        await db.commit()

        ctx = SimpleNamespace(
            factory=factory,
            owner_id=int(owner.id),
            outsider_id=int(outsider.id),
            conv_id=int(conv.id),
            turn_id=turn_id,
            owner_mat_id=int(owner_mat.id),
            outsider_mat_id=int(outsider_mat.id),
            owner_ch_id=int(owner_ch.id),
            outsider_ch_id=int(outsider_ch.id),
            owner_goal_id=int(owner_goal.id),
            owner_task_id=int(owner_task.id),
            outsider_task_id=int(outsider_task.id),
        )

    yield ctx
    await engine.dispose()


def test_tool_schemas_registration_and_skill_isolation():
    assert "start_pomodoro" in COACH_READ_TOOLS
    pomo_spec = COACH_READ_TOOLS["start_pomodoro"]
    assert pomo_spec.permission == "owner_write_explicit"
    assert pomo_spec.risk_level == "bounded_write"
    assert pomo_spec.kind == "pomodoro_direct"
    assert pomo_spec.parallel_safe is False
    assert pomo_spec.label == "启动番茄钟"

    new_draft_names = {
        "import_material",
        "add_concept_links",
        "complete_task",
        "create_learning_roadmap",
    }
    assert new_draft_names.issubset(set(COACH_DRAFT_TOOLS))
    for name in new_draft_names:
        spec = COACH_DRAFT_TOOLS[name]
        assert spec.kind == "write_draft"
        assert spec.risk_level == "pending_write"
        assert spec.requires_confirmation is True
        assert spec.parallel_safe is False
        assert spec.arguments.model_json_schema().get("additionalProperties") is False
        with pytest.raises(ValidationError):
            spec.validate({"user_id": 999}, user_id=7)

    # Read-only / custom skills must never inherit bounded_write or draft tools.
    custom_tools = coach_tools_for_skill({"id": "custom_1", "source": "custom"})
    assert "start_pomodoro" not in custom_tools
    for name in new_draft_names:
        assert name not in custom_tools

    quiz_tools = coach_tools_for_skill({"id": "quiz", "source": "builtin"})
    assert "start_pomodoro" not in quiz_tools
    for name in new_draft_names:
        assert name not in quiz_tools


def test_argument_validators_for_all_five_tools():
    # import_material: url mode requires http(s) url
    import_spec = COACH_DRAFT_TOOLS["import_material"]
    ok_url = import_spec.validate(
        {"mode": "url", "title": "好文章", "url": "https://example.com/article", "folder_path": "AI/Agent"},
        user_id=1,
    )
    assert ok_url["mode"] == "url"
    with pytest.raises(ValidationError):
        import_spec.validate({"mode": "url", "title": "缺链接"}, user_id=1)
    with pytest.raises(ValidationError):
        import_spec.validate({"mode": "url", "title": "坏协议", "url": "ftp://example.com/a"}, user_id=1)

    # import_material: markdown mode requires non-empty content
    ok_md = import_spec.validate(
        {"mode": "markdown", "title": "学习讲义", "content": "# 标题\n内容"},
        user_id=1,
    )
    assert ok_md["mode"] == "markdown"
    with pytest.raises(ValidationError):
        import_spec.validate({"mode": "markdown", "title": "空内容", "content": "   "}, user_id=1)

    # start_pomodoro bounds
    pomo_spec = COACH_READ_TOOLS["start_pomodoro"]
    assert pomo_spec.validate({"task_name": "上下文工程", "duration_minutes": 45}, user_id=1)["duration_minutes"] == 45
    with pytest.raises(ValidationError):
        pomo_spec.validate({"task_name": "太短", "duration_minutes": 3}, user_id=1)
    with pytest.raises(ValidationError):
        pomo_spec.validate({"task_name": "太长", "duration_minutes": 200}, user_id=1)
    with pytest.raises(ValidationError):
        pomo_spec.validate({"task_name": "   ", "duration_minutes": 25}, user_id=1)

    # add_concept_links
    concept_spec = COACH_DRAFT_TOOLS["add_concept_links"]
    valid_cl = concept_spec.validate(
        {
            "concepts": [{"name": "注意力机制", "summary": "权重分配", "domain": "深度学习"}],
            "edges": [{"source": "注意力机制", "target": "Transformer", "relation_type": "prerequisite"}],
        },
        user_id=1,
    )
    assert len(valid_cl["concepts"]) == 1
    with pytest.raises(ValidationError):
        concept_spec.validate({"concepts": []}, user_id=1)

    # complete_task
    task_spec = COACH_DRAFT_TOOLS["complete_task"]
    assert task_spec.validate({"task_id": 12, "title": "完成复盘"}, user_id=1)["task_id"] == 12
    with pytest.raises(ValidationError):
        task_spec.validate({"task_id": 0, "title": "非法任务"}, user_id=1)

    # create_learning_roadmap requires >= 2 stages
    roadmap_spec = COACH_DRAFT_TOOLS["create_learning_roadmap"]
    with pytest.raises(ValidationError):
        roadmap_spec.validate(
            {
                "goal_title": "单阶段失败",
                "stages": [{"title": "阶段一", "nodes": [{"title": "节点1"}]}],
            },
            user_id=1,
        )


@pytest.mark.parametrize(
    ("prompt", "expected_tools"),
    [
        ("帮我查资料并导入到资料库", {"import_material", "web_search", "fetch_url"}),
        ("我想现在开始学习 45 分钟的上下文工程", {"start_pomodoro"}),
        ("start a 25 min pomodoro now", {"start_pomodoro"}),
        ("把今天讨论的这几个概念关系加入星图", {"add_concept_links", "trace_concept_graph"}),
        ("我学完了今天的任务，帮我打勾完成", {"complete_task", "get_today_tasks"}),
        ("我想从零学 Rust，帮我设计一个学习路线", {"create_learning_roadmap", "get_learning_roadmap"}),
    ],
)
def test_contextual_tool_hints_surface_extended_tools(prompt: str, expected_tools: set[str]):
    all_tools = coach_tools_for_skill(None, message=prompt)
    surface = build_progressive_tool_surface(all_tools, message=prompt)
    assert expected_tools.issubset(set(surface.initial_tools))


@pytest.mark.asyncio
async def test_start_pomodoro_creates_row_guards_running_and_drops_unowned_refs(db_ctx):
    # First call: valid owned task/chapter + unowned chapter test
    res = await execute_start_pomodoro_tool(
        db_ctx.owner_id,
        {
            "task_name": "上下文工程深度阅读",
            "duration_minutes": 45,
            "task_id": db_ctx.owner_task_id,
            "chapter_id": db_ctx.outsider_ch_id,  # unowned -> must be silently dropped
        },
        sessionmaker=db_ctx.factory,
    )
    assert res["status"] == "started"
    pomo = res["pomodoro"]
    assert pomo["task_name"] == "上下文工程深度阅读"
    assert pomo["duration"] == 45.0
    assert pomo["planned_duration"] == 45.0
    assert pomo["task_id"] == db_ctx.owner_task_id
    assert pomo["chapter_id"] is None
    assert pomo["started_at"]

    # Second call while running: must NOT overwrite or create a second row
    res2 = await execute_start_pomodoro_tool(
        db_ctx.owner_id,
        {"task_name": "另一个任务", "duration_minutes": 25},
        sessionmaker=db_ctx.factory,
    )
    assert res2["status"] == "already_running"
    assert res2["pomodoro"]["id"] == pomo["id"]
    assert res2["message"] == "当前已有一个进行中的番茄钟"

    async with db_ctx.factory() as db:
        count = await db.scalar(select(func.count(Pomodoro.id)).where(Pomodoro.user_id == db_ctx.owner_id))
        assert count == 1
        # Age the running pomodoro past 3 hours -> should allow a new start
        row = await db.get(Pomodoro, pomo["id"])
        assert row is not None
        row.started_at = utc_now_db() - timedelta(hours=4)
        await db.commit()

    res3 = await execute_start_pomodoro_tool(
        db_ctx.owner_id,
        {
            "task_name": "新一轮专注",
            "duration_minutes": 30,
            "task_id": db_ctx.outsider_task_id,  # unowned -> dropped
            "chapter_id": db_ctx.owner_ch_id,    # owned -> kept
        },
        sessionmaker=db_ctx.factory,
    )
    assert res3["status"] == "started"
    assert res3["pomodoro"]["id"] != pomo["id"]
    assert res3["pomodoro"]["task_id"] is None
    assert res3["pomodoro"]["chapter_id"] == db_ctx.owner_ch_id


@pytest.mark.asyncio
async def test_run_turn_emits_pomodoro_started_event_and_digest(db_ctx):
    codec = ChatCompletionsCodec()
    provider = SimpleNamespace(
        codec=codec,
        model="fake-model",
        model_profile=resolve_profile("openai", "fake-model"),
    )
    dispatcher = build_coach_tool_dispatcher(
        user_id=db_ctx.owner_id,
        conversation_id=db_ctx.conv_id,
        turn_id=db_ctx.turn_id,
        selected_skill=None,
        search_settings={},
        search_allowed=False,
        enabled_tools={"start_pomodoro": COACH_READ_TOOLS["start_pomodoro"]},
    )
    calls_made = 0

    async def fake_transport(_provider, _codec, _body):
        nonlocal calls_made
        calls_made += 1
        if calls_made == 1:
            yield NormalizedEvent(
                "ToolCallDone",
                {
                    "id": "pomo-call-1",
                    "name": "start_pomodoro",
                    "arguments": {"task_name": "专注学 Rust", "duration_minutes": 40},
                },
            )
        else:
            yield NormalizedEvent("TextDelta", {"text": "已为你开启 40 分钟专注番茄钟！"})

    events = []
    async for item in run_turn(
        provider=provider,
        messages=[{"role": "user", "content": "帮我开始 40 分钟的 Rust 专注番茄钟"}],
        system_prompt="你是教练",
        enabled_tools={"start_pomodoro": COACH_READ_TOOLS["start_pomodoro"]},
        execute=dispatcher,
        user_id=db_ctx.owner_id,
        stream_transport=fake_transport,
    ):
        events.append(item)

    pomo_events = [e for e in events if isinstance(e, dict) and e.get("type") == "pomodoro_started"]
    assert len(pomo_events) == 1
    assert pomo_events[0]["pomodoro"]["task_name"] == "专注学 Rust"
    assert pomo_events[0]["pomodoro"]["duration"] == 40.0
    assert pomo_events[0]["pomodoro"]["planned_duration"] == 40.0

    finished = [e for e in events if isinstance(e, dict) and e.get("type") == "tool_call_finished"]
    assert len(finished) == 1
    assert "已启动番茄钟" in finished[0]["summary"]
    assert "40 分钟" in finished[0]["summary"]

    # Second run_turn while running: must NOT emit pomodoro_started again
    calls_made = 0
    events2 = []
    async for item in run_turn(
        provider=provider,
        messages=[{"role": "user", "content": "再开一个番茄钟"}],
        system_prompt="你是教练",
        enabled_tools={"start_pomodoro": COACH_READ_TOOLS["start_pomodoro"]},
        execute=dispatcher,
        user_id=db_ctx.owner_id,
        stream_transport=fake_transport,
    ):
        events2.append(item)
    assert not any(isinstance(e, dict) and e.get("type") == "pomodoro_started" for e in events2)
    finished2 = [e for e in events2 if isinstance(e, dict) and e.get("type") == "tool_call_finished"]
    assert "已有进行中的番茄钟" in finished2[0]["summary"]


@pytest.mark.asyncio
async def test_add_concept_links_draft_and_confirm_writes_graph(db_ctx):
    payload = {
        "concepts": [
            {"name": "Self-Attention", "summary": "序列内部相关性加权", "domain": "LLM"},
            {"name": "Transformer", "summary": "基于注意力的序列架构", "domain": "LLM"},
            {"name": "RNN", "summary": "循环神经网络", "domain": "LLM"},
        ],
        "edges": [
            {
                "source": "self-attention",  # case-insensitive match
                "target": "Transformer",
                "relation_type": "prerequisite",
                "note": "先理解自注意力再看整体架构",
            },
            {
                "source": "Transformer",
                "target": "RNN",
                "relation_type": "contrasts",
                "note": "并行计算 vs 逐步递归",
            },
            {
                "source": "Transformer",
                "target": "上下文工程",  # auto-upserts endpoint concept
                "relation_type": "extends",
                "note": "长上下文能力支撑上下文工程",
            },
        ],
    }
    draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-concept-1",
        "add_concept_links",
        payload,
        sessionmaker=db_ctx.factory,
    )
    assert draft["status"] == "pending"
    assert "3 个概念" in _digest_result("add_concept_links", draft)

    # Before confirmation, no concepts or edges exist
    async with db_ctx.factory() as db:
        assert await db.scalar(select(func.count(Concept.id))) == 0
        assert await db.scalar(select(func.count(ConceptEdge.id))) == 0

        confirmed = await decide_action_draft(db, db_ctx.owner_id, draft["id"], "confirm")
        assert confirmed["status"] == "confirmed"
        res = confirmed["result"]
        assert res["intent"] == "add_concept_links"
        assert len(res["created"]["concepts"]) == 4
        assert len(res["created"]["edges"]) == 3

        edge_types = {e["edge_type"] for e in res["created"]["edges"]}
        assert edge_types == {"prerequisite_of", "contradicts", "related_to"}

        db_concepts = (await db.scalars(select(Concept).where(Concept.user_id == db_ctx.owner_id))).all()
        assert len(db_concepts) == 4
        sa = next(c for c in db_concepts if c.name_normalized == "self-attention")
        assert sa.domain_tag == "LLM"
        assert sa.description == "序列内部相关性加权"

        db_edges = (await db.scalars(select(ConceptEdge).where(ConceptEdge.user_id == db_ctx.owner_id))).all()
        assert len(db_edges) == 3
        prereq_edge = next(e for e in db_edges if e.edge_type == "prerequisite_of")
        assert prereq_edge.rationale == "先理解自注意力再看整体架构"


@pytest.mark.asyncio
async def test_complete_task_draft_confirm_and_reject_unowned(db_ctx):
    draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-task-1",
        "complete_task",
        {"task_id": db_ctx.owner_task_id, "title": "精读第1章并整理要点", "note": "已手写笔记验证"},
        sessionmaker=db_ctx.factory,
    )
    assert "精读第1章并整理要点" in _digest_result("complete_task", draft)

    async with db_ctx.factory() as db:
        confirmed = await decide_action_draft(db, db_ctx.owner_id, draft["id"], "confirm")
        assert confirmed["status"] == "confirmed"
        res = confirmed["result"]
        assert res["intent"] == "complete_task"
        assert res["created"]["task"]["id"] == db_ctx.owner_task_id
        assert res["created"]["task"]["status"] == "completed"
        assert res["created"]["task"]["goal_id"] == db_ctx.owner_goal_id

        task_row = await db.get(Task, db_ctx.owner_task_id)
        assert task_row is not None
        assert task_row.status == "completed"
        assert task_row.completed_at is not None
        assert "已手写笔记验证" in (task_row.description or "")

    # Attempting to confirm a draft targeting another user's task MUST fail with 404
    bad_draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-task-bad",
        "complete_task",
        {"task_id": db_ctx.outsider_task_id, "title": "他人任务"},
        sessionmaker=db_ctx.factory,
    )
    async with db_ctx.factory() as db:
        with pytest.raises(HTTPException) as exc_info:
            await decide_action_draft(db, db_ctx.owner_id, bad_draft["id"], "confirm")
        assert exc_info.value.status_code == 404
        outsider_row = await db.get(Task, db_ctx.outsider_task_id)
        assert outsider_row is not None
        assert outsider_row.status == "pending"


@pytest.mark.asyncio
async def test_create_learning_roadmap_draft_confirm_readable_by_get_learning_roadmap(db_ctx):
    payload = {
        "goal_title": "从零掌握 Rust 异步编程",
        "goal_description": "理解所有权与 Tokio 并发模型",
        "material_id": db_ctx.owner_mat_id,
        "stages": [
            {
                "title": "阶段一：所有权与借用基础",
                "objective": "写出无编译报错的借用与生命周期代码",
                "nodes": [
                    {"title": "所有权与 Move 语义", "objective": "区分 Copy 与 Move", "why": "Rust 内存安全根基"},
                    {"title": "引用与借用检查器", "objective": "解决可变与不可变借用冲突", "why": "避免数据竞争"},
                ],
            },
            {
                "title": "阶段二：Future 与 Tokio 运行时",
                "objective": "构建高并发异步网络服务",
                "nodes": [
                    {"title": "Future Trait 与 Pin", "objective": "手写最小 Future", "why": "理解 async/await 本质"},
                    {"title": "Tokio 任务调度与通道", "objective": "实现并发抓取器", "why": "工程实战核心"},
                ],
            },
        ],
    }
    draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-roadmap-1",
        "create_learning_roadmap",
        payload,
        sessionmaker=db_ctx.factory,
    )
    assert "从零掌握 Rust 异步编程" in _digest_result("create_learning_roadmap", draft)

    async with db_ctx.factory() as db:
        confirmed = await decide_action_draft(db, db_ctx.owner_id, draft["id"], "confirm")
        assert confirmed["status"] == "confirmed"
        res = confirmed["result"]
        assert res["intent"] == "create_learning_roadmap"
        goal_info = res["created"]["goal"]
        version_id = res["created"]["roadmap_version_id"]
        assert goal_info["title"] == "从零掌握 Rust 异步编程"
        assert goal_info["material_id"] == db_ctx.owner_mat_id
        assert res["created"]["preview_path"] == f"/roadmap?goal_id={goal_info['id']}"

        version_row = await db.get(LearningRoadmapVersion, version_id)
        assert version_row is not None
        assert version_row.status == "active"
        assert version_row.goal_id == goal_info["id"]

    # Verify get_learning_roadmap reads the exact created roadmap!
    view = await read_learning_roadmap(db_ctx.owner_id, {"goal_id": goal_info["id"]})
    assert view["goal_id"] == goal_info["id"]
    assert view["goal_title"] == "从零掌握 Rust 异步编程"
    assert view["confirmed"] is True
    assert view["active_version_id"] == version_id
    assert len(view["active_stages"]) == 2
    assert view["active_stages"][0]["title"] == "阶段一：所有权与借用基础"
    assert [n["title"] for n in view["active_stages"][0]["nodes"]] == [
        "所有权与 Move 语义",
        "引用与借用检查器",
    ]
    assert [n["title"] for n in view["active_stages"][1]["nodes"]] == [
        "Future Trait 与 Pin",
        "Tokio 任务调度与通道",
    ]


@pytest.mark.asyncio
async def test_import_material_draft_delegates_to_web_material_importer(db_ctx, monkeypatch):
    fake_url_import = AsyncMock(
        return_value={
            "id": 701,
            "title": "Effective Context Engineering",
            "folder_path": "AI/Agent",
            "localized_image_count": 3,
            "failed_image_count": 0,
        }
    )
    fake_md_import = AsyncMock(
        return_value={
            "id": 702,
            "title": "自整理 Attention 讲义",
            "folder_path": "AI/基础",
            "localized_image_count": 0,
            "failed_image_count": 0,
        }
    )
    fake_mod = ModuleType("app.services.web_material_importer")
    fake_mod.import_url_as_material = fake_url_import  # type: ignore[attr-defined]
    fake_mod.import_markdown_as_material = fake_md_import  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.services.web_material_importer", fake_mod)

    # 1. URL mode
    url_draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-import-url",
        "import_material",
        {
            "mode": "url",
            "title": "Effective Context Engineering",
            "url": "https://example.com/context-eng",
            "folder_path": "AI/Agent",
        },
        sessionmaker=db_ctx.factory,
    )
    assert "Effective Context Engineering" in _digest_result("import_material", url_draft)

    async with db_ctx.factory() as db:
        confirmed_url = await decide_action_draft(db, db_ctx.owner_id, url_draft["id"], "confirm")
        assert confirmed_url["status"] == "confirmed"
        res_url = confirmed_url["result"]
        assert res_url["intent"] == "import_material"
        assert res_url["created"]["material"] == {
            "id": 701,
            "title": "Effective Context Engineering",
            "folder_path": "AI/Agent",
            "localized_image_count": 3,
            "failed_image_count": 0,
        }
        assert fake_url_import.await_count == 1
        call_args = fake_url_import.await_args
        assert call_args.args[1].id == db_ctx.owner_id
        assert call_args.kwargs == {
            "url": "https://example.com/context-eng",
            "title": "Effective Context Engineering",
            "folder_path": "AI/Agent",
            "sync_to_rag": True,
        }

    # 2. Markdown mode
    md_draft = await create_action_draft(
        db_ctx.owner_id,
        db_ctx.conv_id,
        db_ctx.turn_id,
        "call-import-md",
        "import_material",
        {
            "mode": "markdown",
            "title": "自整理 Attention 讲义",
            "content": "# Attention\nQ K V 详解",
            "folder_path": "AI/基础",
            "source_url": "https://example.com/ref",
        },
        sessionmaker=db_ctx.factory,
    )
    async with db_ctx.factory() as db:
        confirmed_md = await decide_action_draft(db, db_ctx.owner_id, md_draft["id"], "confirm")
        assert confirmed_md["status"] == "confirmed"
        res_md = confirmed_md["result"]
        assert res_md["intent"] == "import_material"
        assert res_md["created"]["material"]["id"] == 702
        assert fake_md_import.await_count == 1
        md_call = fake_md_import.await_args
        assert md_call.args[1].id == db_ctx.owner_id
        assert md_call.kwargs == {
            "title": "自整理 Attention 讲义",
            "content": "# Attention\nQ K V 详解",
            "folder_path": "AI/基础",
            "source_url": "https://example.com/ref",
            "sync_to_rag": True,
        }
