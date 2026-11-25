"""Stage D: AI may prepare a versioned roadmap draft, never publish or fabricate mastery."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.user import User
from app.models.goal import Goal, Task
from app.models.learning_roadmap import LearningRoadmapVersion
from app.services.roadmap_version_service import confirm_draft, get_draft
from app.services import roadmap_skill_tools
from app.services.tool_registry import COACH_ROADMAP_TOOLS, coach_tools_for_skill
from scripts.activate_learning_route_v2 import execute

DATA = json.loads(
    (Path(__file__).resolve().parents[2] /
     "docs/learning/2026-11-15_ai-application-engineering-route-v2-structured.json")
    .read_text(encoding="utf-8")
)


@pytest.mark.asyncio
async def test_agent_tool_can_edit_one_card_but_never_activates_until_human_confirms(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "stage-d.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            db.add(User(id=1, username="stage_d_owner", email="stage_d_owner@invalid.test", hashed_password="x"))
            db.add(User(id=2, username="stage_d_other", email="stage_d_other@invalid.test", hashed_password="x"))
            db.add(Goal(id=2, user_id=1, title="AI 应用开发求职学习路线 V1"))
            db.add(Goal(id=3, user_id=2, title="Other user's project"))
            db.add(Task(id=8, goal_id=2, title="Important old task",
                        status="pending", roadmap_node_key=None))
            await db.commit()
        with patch("scripts.activate_learning_route_v2.async_session_maker", sessions), \
             patch("app.services.roadmap_skill_tools.async_session_maker", sessions):
            initial = await execute(DATA, user_id=1, goal_id=2, apply=True)
            active_id = initial["active_id"]
            current = await roadmap_skill_tools.read_learning_roadmap(
                1, {"goal_id": 2, "focus_node_key": "v2_A03"})
            assert current["active_version_id"] == active_id
            assert sum(len(s["nodes"]) for s in current["active_stages"]) == 30
            assert current["pending_draft"] is None
            assert any(n["key"] == "v2_A03" for s in current["active_stages"] for n in s["nodes"])

            with pytest.raises(HTTPException) as other:
                await roadmap_skill_tools.read_learning_roadmap(2, {"goal_id": 2})
            assert other.value.status_code == 404

            # Typed tool schema strips unsupported fields and rejects wrong types.
            args = COACH_ROADMAP_TOOLS["prepare_roadmap_changes"].validate({
                "goal_id": 2, "expected_active_version_id": active_id,
                "operations": [{"action": "node_edit", "node_key": "v2_A03",
                                "assessment_criteria": "新增正常、未授权、422、500 四种集成回归；保存真实测试输出"}],
            }, user_id=1)
            result = await roadmap_skill_tools.prepare_roadmap_changes(1, args)
            assert result["type"] == "roadmap_draft_ready"
            assert result["requires_human_confirmation"] is True
            assert result["formal_route_unchanged"] is True
            assert result["preview_path"].startswith("/roadmap?goal_id=2&draft=")

            async with sessions() as db:
                original = await db.get(LearningRoadmapVersion, active_id)
                assert original.status == "active"
                source = next(n for s in original.stages_nodes_snapshot["stages"]
                              for n in s["nodes"] if n["key"] == "v2_A03")
                assert "新增正常" not in source["assessment_criteria"]
                unchanged_task = await db.get(Task, 8)
                assert unchanged_task.title == "Important old task"

            inspected = await roadmap_skill_tools.read_learning_roadmap(
                1, {"goal_id": 2, "focus_node_key": "v2_A03"})
            pending = inspected["pending_draft"]
            assert pending and pending["id"] == result["draft_id"]
            assert pending["revision"] == result["revision"]
            adjusted = next(n for s in pending["stages"] for n in s["nodes"] if n["key"] == "v2_A03")
            assert "新增正常" in adjusted["assessment_criteria"]
            assert sum(len(s["nodes"]) for s in pending["stages"]) == 30

            # No stale write or silent mandatory P0 downgrading.
            with pytest.raises(HTTPException) as stale:
                await roadmap_skill_tools.prepare_roadmap_changes(1, {
                    "goal_id": 2, "expected_active_version_id": active_id,
                    "expected_draft_revision": result["revision"] - 1,
                    "operations": [{"action": "node_edit", "node_key": "v2_A03", "title": "stale"}],
                })
            assert stale.value.status_code == 409
            with pytest.raises(HTTPException) as guard:
                await roadmap_skill_tools.prepare_roadmap_changes(1, {
                    "goal_id": 2, "expected_active_version_id": active_id,
                    "expected_draft_revision": result["revision"],
                    "operations": [{"action": "node_edit", "node_key": "v2_G02", "required": False}],
                })
            assert guard.value.status_code == 422
            with pytest.raises(HTTPException) as unauthorized:
                await roadmap_skill_tools.prepare_roadmap_changes(2, {
                    "goal_id": 2, "expected_active_version_id": active_id,
                    "operations": [{"action": "node_edit", "node_key": "v2_A03", "title": "cross-user"}],
                })
            assert unauthorized.value.status_code == 404

            # Only the human-confirm flow promotes the pending route.
            async with sessions() as db:
                draft = await get_draft(db, 1, result["draft_id"])
                confirmed = await confirm_draft(
                    db, 1, result["draft_id"],
                    expected_revision=draft["revision"], preview_hash=draft["preview_hash"],
                    auto_shift_unlocked=False,
                )
                assert confirmed["status"] == "active"
                await db.commit()
            reread = await roadmap_skill_tools.read_learning_roadmap(1, {"goal_id": 2})
            assert reread["active_version_id"] == result["draft_id"]
            async with sessions() as db:
                saved_versions = (await db.scalars(select(LearningRoadmapVersion).order_by(
                    LearningRoadmapVersion.version))).all()
                assert [v.status for v in saved_versions] == ["archived", "active"]
                assert (await db.scalar(select(func.count(Task.id)).where(Task.goal_id == 2))) == 1
    finally:
        await engine.dispose()


def test_only_builtin_roadmap_skill_receives_pending_draft_tools():
    builtin = coach_tools_for_skill({"id": "roadmap", "source": "builtin"})
    custom = coach_tools_for_skill({"id": "custom:3", "source": "custom"})
    review = coach_tools_for_skill({"id": "review", "source": "builtin"})
    assert "get_learning_roadmap" in builtin
    assert "prepare_roadmap_changes" in builtin
    assert builtin["prepare_roadmap_changes"].kind == "roadmap_draft"
    assert builtin["prepare_roadmap_changes"].requires_confirmation
    for group in (custom, review):
        assert "prepare_roadmap_changes" not in group
        assert "remember" not in group
        assert "create_goal_tasks" not in group
        assert "record_practice_result" not in group
        assert all(spec.risk_level == "read_only" for spec in group.values())
