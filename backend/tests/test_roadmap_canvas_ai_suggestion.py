"""AI single-card recommendations must never persist without user action."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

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


async def _suggest(raw, *, direct=0, truncated=False):
    node = {"key": "n", "title": "Tool Calling", "why": "原说明", "assessment_criteria": "原验收",
            "evidence_counts": {"direct": direct}}
    row = SimpleNamespace(status="draft", revision=2, stages_nodes_snapshot={"stages": [{"nodes": [node]}]})
    db = SimpleNamespace(scalar=AsyncMock(return_value=row))
    provider = SimpleNamespace(chat=AsyncMock(return_value=raw), last_response_truncated=truncated)
    if isinstance(raw, Exception):
        provider.chat.side_effect = raw
    with patch("app.ai.factory.AIProviderFactory.create_provider", new=AsyncMock(return_value=provider)):
        result = await suggest_node_edit(db, 1, 7, 2, "n", "改进验收标准")
    provider.chat.assert_awaited_once()
    assert result["applied"] is False
    assert (result["draft_id"], result["revision"], result["node_key"]) == (7, 2, "n")
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [
    '{}', '[]', '{"reason":"已修改"}', '{"why":"  "}', '{"why":false}',
    '{"title":"新标题","status":"mastered"}', '{"why":"截断', '{"why":"一"}{"why":"二"}',
])
async def test_missing_or_invalid_candidate_is_not_an_edit(raw):
    result = await _suggest(raw)
    assert result["status"] == "not_generated"
    assert result["suggested"] is None and not result["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("raw,direct", [
    ('{"title":"  Tool   Calling  ","reason":"已改进"}', 0), ('{"title":"改名"}', 1),
])
async def test_unchanged_after_normalization_or_protected_title_is_not_a_preview(raw, direct):
    result = await _suggest(raw, direct=direct)
    assert result["status"] == "unchanged"
    assert result["suggested"] is None and not result["reason"]


@pytest.mark.asyncio
async def test_only_nonempty_editable_fields_from_complete_responses_can_change():
    raw = '```json\n{"title":"改名","why":" ","assessment_criteria":"测试异常"}\n```'
    assert (await _suggest(raw, truncated=True))["status"] == "not_generated"
    result = await _suggest(raw, direct=1)
    assert result["status"] == "suggested"
    assert result["suggested"] == {"title": "Tool Calling", "why": "原说明", "assessment_criteria": "测试异常"}


@pytest.mark.asyncio
async def test_provider_failure_returns_retryable_error_without_provider_text():
    with pytest.raises(HTTPException) as error:
        await _suggest(TimeoutError("private provider text"))
    assert error.value.status_code == 503
    assert "private" not in error.value.detail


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
            assert suggestion["status"] == "suggested"
            assert suggestion["suggested"]["assessment_criteria"] == "独立通过异常测试"
            after = await get_draft(db, user.id, before["id"])
            assert after["revision"] == before["revision"]
            assert after["preview_hash"] == before["preview_hash"]
            assert after["route"]["stages"][0]["nodes"][0]["title"] == node["title"]
    finally:
        await engine.dispose()
