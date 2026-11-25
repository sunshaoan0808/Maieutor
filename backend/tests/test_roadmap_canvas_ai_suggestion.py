"""AI single-card recommendations must never persist without user action."""
import pytest
from unittest.mock import AsyncMock, patch

import app.models  # noqa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.database import Base
from app.models.goal import Goal
from app.models.user import User
from app.services.roadmap_version_service import create_draft, get_draft
from app.services.roadmap_canvas_service import suggest_node_edit


class FakeProvider:
    max_output_tokens = 1500

    async def chat(self, messages, system_prompt=None, temperature=None):
        assert "当前待编辑节点数据" in messages[0]["content"]
        assert "仅输出纯 JSON" in system_prompt
        return '{"title":"更完善的节点","why":"聚焦执行原理","assessment_criteria":"独立通过异常测试","reason":"增强验收"}'


@pytest.mark.asyncio
async def test_model_suggestion_only_changes_a_proposal_not_saved_route(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "suggest.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            user = User(username="suggest-user", email="suggest@test.invalid", hashed_password="hash")
            db.add(user)
            await db.flush()
            goal = Goal(user_id=user.id, title="Agent")
            db.add(goal)
            await db.flush()
            before = await create_draft(db, user.id, goal_id=goal.id,
                                        diagnostic_run_id=None, use_ai_summary=False)
            node = before["route"]["stages"][0]["nodes"][0]
            with patch("app.ai.factory.AIProviderFactory.create_provider",
                       new=AsyncMock(return_value=FakeProvider())):
                suggestion = await suggest_node_edit(
                    db, user.id, before["id"], before["revision"],
                    node["key"], "修改这个节点的验收要求")
            assert suggestion["applied"] is False
            assert suggestion["suggested"]["assessment_criteria"] == "独立通过异常测试"
            after = await get_draft(db, user.id, before["id"])
            assert after["revision"] == before["revision"]
            assert after["preview_hash"] == before["preview_hash"]
            assert after["route"]["stages"][0]["nodes"][0]["title"] == node["title"]
    finally:
        await engine.dispose()
