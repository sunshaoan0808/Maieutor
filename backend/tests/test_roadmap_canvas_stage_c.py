"""Stage C canvas import/edit security and revision persistence."""
import copy
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa
from app.database import Base
from app.models.goal import Goal, Task
from app.models.user import User
from app.services.roadmap_canvas_service import parse_outline, import_canvas, edit_canvas
from app.services.roadmap_version_service import (
    RoadmapVersionConflict, confirm_draft, create_draft, current_view,
)


def test_parse_markdown_and_json_preserves_explicit_nodes():
    parsed = parse_outline("## 阶段一：Python\n- async 基础\n- FastAPI\n## 阶段二：Agent\n1. Tool Calling\n2. Checkpoint")
    assert [s["title"] for s in parsed] == ["Python", "Agent"]
    assert [n["title"] for n in parsed[1]["nodes"]] == ["Tool Calling", "Checkpoint"]
    doc = parse_outline('{"stages":[{"title":"RAG","nodes":[{"title":"检索","assessment_criteria":"独立调试"}]}]}')
    assert doc[0]["nodes"][0]["criteria"] == "独立调试"
    mixed = '这个方案可以采用：\n' + chr(96) * 3 + 'json\n' + '{"stages":[{"title":"Agent","nodes":[{"title":"Tool Calling"}]}]}' + '\n' + chr(96) * 3
    assert parse_outline(mixed)[0]["nodes"][0]["title"] == "Tool Calling"
    with pytest.raises(HTTPException):
        parse_outline("今天我要变厉害，谢谢")


@pytest.mark.asyncio
async def test_canvas_only_mutates_drafts_requires_revision_and_confirmation(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "canvas.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="canvas-user", email="canvas-user@test.invalid", hashed_password="hash", is_active=True)
            stranger = User(username="canvas-other", email="canvas-other@test.invalid", hashed_password="hash", is_active=True)
            db.add_all([owner, stranger])
            await db.flush()
            goal = Goal(user_id=owner.id, title="AI 应用开发")
            db.add(goal)
            await db.flush()
            draft = await create_draft(db, owner.id, goal_id=goal.id, diagnostic_run_id=None, use_ai_summary=False)
            original = copy.deepcopy(draft["route"]["stages"])
            stage = original[0]
            node = stage["nodes"][0]
            patched = await edit_canvas(db, owner.id, draft["id"], draft["revision"], {
                "action": "node_edit", "node_key": node["key"], "why": "先验证请求参数安全"
            })
            assert patched["route"]["stages"][0]["nodes"][0]["why"] == "先验证请求参数安全"
            assert patched["revision"] == draft["revision"] + 1
            assert patched["preview_hash"] != draft["preview_hash"]
            with pytest.raises(RoadmapVersionConflict):
                await edit_canvas(db, owner.id, draft["id"], draft["revision"], {
                    "action": "node_edit", "node_key": node["key"], "title": "旧请求"
                })
            with pytest.raises(HTTPException) as exc:
                await edit_canvas(db, stranger.id, draft["id"], patched["revision"], {
                    "action": "node_edit", "node_key": node["key"], "title": "越权"
                })
            assert exc.value.status_code == 404
            added = await edit_canvas(db, owner.id, draft["id"], patched["revision"], {
                "action": "node_add", "stage_key": stage["key"], "title": "输入合法性审计"
            })
            new_node = added["route"]["stages"][0]["nodes"][-1]
            assert new_node["status"] == "needs_diagnosis"
            assert new_node["evidence"] == []
            # Preview remains unconfirmed until explicit confirmation.
            assert (await current_view(db, owner.id, goal_id=goal.id))["confirmed"] is False
            confirmed = await confirm_draft(
                db, owner.id, draft["id"],
                expected_revision=added["revision"], preview_hash=added["preview_hash"],
                direction_change_acknowledged=False, auto_shift_unlocked=False,
            )
            assert confirmed["status"] == "active"
            with pytest.raises(RoadmapVersionConflict):
                await edit_canvas(db, owner.id, draft["id"], confirmed["revision"], {
                    "action": "node_edit", "node_key": node["key"], "title": "修改已确认"
                })
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_import_markdown_keeps_existing_task_nodes_and_blocks_destructive_removal(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "canvas-import.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            user = User(username="import-user", email="import-user@test.invalid", hashed_password="hash", is_active=True)
            db.add(user)
            await db.flush()
            goal = Goal(user_id=user.id, title="RAG 与 Agent")
            db.add(goal)
            await db.flush()
            draft = await create_draft(db, user.id, goal_id=goal.id, diagnostic_run_id=None, use_ai_summary=False)
            key = draft["route"]["stages"][0]["nodes"][0]["key"]
            db.add(Task(goal_id=goal.id, title="关键任务", status="pending", roadmap_node_key=key))
            await db.flush()
            with pytest.raises(RoadmapVersionConflict) as exc:
                await import_canvas(db, user.id, goal.id, "## 阶段一：新路线\n- 全新任务")
            assert exc.value.code == "NODE_HAS_TASKS"
            await db.rollback()
    finally:
        await engine.dispose()

@pytest.mark.asyncio
async def test_optional_ai_parsing_requires_opt_in_and_revalidates_result():
    from unittest.mock import AsyncMock, patch
    from app.services.roadmap_canvas_service import parse_outline_with_optional_ai

    prose = '学习方向是 Agent 工程：需要先会工具调用，再练错误恢复。'
    with pytest.raises(HTTPException):
        await parse_outline_with_optional_ai(object(), 42, prose, False)

    class FakeProvider:
        max_output_tokens = 3000

        async def chat(self, messages, system_prompt=None, temperature=None):
            assert '外部平台学习路线原文' in messages[0]['content']
            assert '不新增没有提到的课程' in system_prompt
            return '{"stages":[{"title":"Agent 工程","nodes":[{"title":"工具调用"},{"title":"错误恢复"}]}]}'

    factory = AsyncMock(return_value=FakeProvider())
    with patch('app.ai.factory.AIProviderFactory.create_provider', new=factory):
        stages = await parse_outline_with_optional_ai(object(), 42, prose, True)
    assert [node['title'] for node in stages[0]['nodes']] == ['工具调用', '错误恢复']
    factory.assert_awaited_once()

@pytest.mark.asyncio
async def test_pending_canvas_is_owner_scoped_and_reuses_existing_draft(tmp_path):
    from app.services.roadmap_canvas_service import pending_canvas
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path / 'pending.db'))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username='pending1', email='pending1@invalid.test', hashed_password='hash')
            other = User(username='pending2', email='pending2@invalid.test', hashed_password='hash')
            db.add_all([owner, other]); await db.flush()
            goal = Goal(user_id=owner.id, title='AI Agent')
            db.add(goal); await db.flush()
            assert await pending_canvas(db, owner.id, goal.id) is None
            created = await create_draft(db, owner.id, goal_id=goal.id, diagnostic_run_id=None, use_ai_summary=False)
            pending = await pending_canvas(db, owner.id, goal.id)
            assert pending is not None and pending['id'] == created['id']
            with pytest.raises(HTTPException) as exc:
                await pending_canvas(db, other.id, goal.id)
            assert exc.value.status_code == 404
    finally:
        await engine.dispose()


def test_custom_roadmap_node_action_routes_to_coach_draft():
    from urllib.parse import unquote
    from app.services.roadmap_canvas_service import new_node

    created = new_node("闭包里的变量")
    assert created["action"]["label"] == "进入教练学习"
    assert created["action"]["path"].startswith("/?draft=")
    assert "闭包里的变量" in unquote(created["action"]["path"])

    legacy = {
        **created,
        "action": {"label": "进入教练学习", "path": "/coach"},
    }
    edited = new_node("闭包与作用域", original=legacy)
    assert edited["action"]["path"].startswith("/?draft=")
    assert "闭包与作用域" in unquote(edited["action"]["path"])
