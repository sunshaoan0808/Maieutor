"""End-to-end integration tests for the 3-tier progressive question distillation pipeline."""
from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from alembic import command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, _alembic_config, get_db
from app.main import app
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services.account_data_graph import classification_map, secret_columns_without_policy
from app.services.chat_tool_dispatch import lesson_tools
from app.services.material_distillation_service import run_chapter_distillation
from app.services.material_service import MaterialService
from app.services.tool_registry import COACH_READ_TOOLS


@pytest_asyncio.fixture
async def e2e_sessions(tmp_path, monkeypatch):
    db_path = tmp_path / "e2e_3tier.sqlite"
    url = f"sqlite+aiosqlite:///{db_path}"
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = _alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        db.add(User(id=1, username="learner_e2e", email="e2e@test.local", hashed_password="x", is_active=True))
    try:
        yield factory
    finally:
        await engine.dispose()


def test_account_graph_and_coach_tool_gating_for_new_tables():
    classes = classification_map()
    assert classes["question_sources"].kind == "owned"
    assert classes["question_analyses"].kind == "owned"
    assert secret_columns_without_policy() == []

    # Coach tool plan_targeted_practice is registered, blocked on server-bound formal retests,
    # and kept available to the Coach AI on non-retest turns.
    assert "plan_targeted_practice" in COACH_READ_TOOLS
    formal_tools = lesson_tools(COACH_READ_TOOLS, {"teaching_move": "independent_check", "allow_questions": True})
    assert "plan_targeted_practice" not in formal_tools
    explain_tools = lesson_tools(
        COACH_READ_TOOLS,
        {"teaching_move": "explain", "explanation_only": True, "allow_questions": False},
    )
    assert "plan_targeted_practice" in explain_tools
    blocked_tools = lesson_tools(
        COACH_READ_TOOLS,
        {"teaching_move": "probe", "allow_questions": True, "block_questions": True},
    )
    assert "plan_targeted_practice" in blocked_tools
    practice_tools = lesson_tools(
        COACH_READ_TOOLS,
        {"teaching_move": "probe", "allow_questions": True},
    )
    assert "plan_targeted_practice" in practice_tools


@pytest.mark.asyncio
async def test_e2e_textbook_partition_avoids_double_distill_and_indexes_tier0(e2e_sessions):
    prose = (
        "第三章 条件概率与信息更新。\n"
        "核心公理：当且仅当第一次抽取结果已公布时，第二次抽红球的条件概率需按剩余球数更新；"
        "若第一次颜色未观测，则由对称性可知第二次抽到红球的边际概率仍等于初始红球比例。\n"
        + ("补充推导说明：请区分物理余球数与观察者可用信息集合之间的本质差异。\n") * 6
    )
    exercises = "\n".join(
        [
            "## 课后习题",
            *[
                f"{i}. 袋中有 {i + 2} 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？"
                for i in range(1, 9)
            ],
            "9. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，若第一次抽完不看颜色，求第二次为红球的概率并说明理由？",
        ]
    )
    chapter_text = prose + "\n\n" + exercises

    async with e2e_sessions.begin() as db:
        mat = Material(
            user_id=1, title="概率论教材.md", file_type="md", doc_role="textbook", content=chapter_text,
        )
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第3章 条件概率", order_index=1, content=chapter_text)
        db.add(ch)
        await db.flush()
        mat_id, ch_id = int(mat.id), int(ch.id)

    seen_prompts: list[str] = []

    class _ProseProvider:
        model = "gpt-test"
        provider_name = "openai"
        base_url = "https://api.example.com/v1"
        max_output_tokens = 8192

        async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None, reasoning_effort=None):
            del system_prompt, temperature, max_tokens, reasoning_effort
            seen_prompts.append(messages[0]["content"])
            return json.dumps(
                {
                    "summary_index": "条件概率依赖观察者已知信息而非单纯物理是否放回",
                    "concepts": [
                        {
                            "title": "未观测与已观测条件概率辨析",
                            "quote": "当且仅当第一次抽取结果已公布时，第二次抽红球的条件概率需按剩余球数更新",
                            "requires": ["等概率抽取", "已公布首次结果"],
                            "supports": "已观测首次颜色后才更新剩余样本空间",
                            "does_not_establish": ["不能推出不放回就必然改变边际概率"],
                            "probe": "第一次不看颜色时第二次抽红的概率是多少？",
                            "rubric": "说明对称性或全概率分解",
                        }
                    ],
                },
                ensure_ascii=False,
            )

        async def aclose(self):
            return None

    res = await run_chapter_distillation(
        e2e_sessions, 1, mat_id, ch_id, provider_override=_ProseProvider(), force=True,
    )
    assert res["status"] == "completed"
    # Prose distillation did NOT waste tokens double-distilling the trailing exercises!
    assert len(seen_prompts) == 1
    assert "课后习题" not in seen_prompts[0]
    assert "若第一次抽完不看颜色" not in seen_prompts[0]

    # Meanwhile Tier 0 automatically indexed all 9 exercises (0 extra LLM tokens)!
    async with e2e_sessions() as db:
        sources = list(
            (
                await db.scalars(
                    select(QuestionSource)
                    .where(
                        QuestionSource.user_id == 1,
                        QuestionSource.source_id == mat_id,
                        QuestionSource.is_active.is_(True),
                    )
                    .order_by(QuestionSource.id.asc())
                )
            ).all()
        )
        assert len(sources) == 9
        assert any("不看颜色" in s.stem for s in sources)


@pytest.mark.asyncio
async def test_e2e_mounted_router_full_3tier_flow_and_material_delete_cleanup(e2e_sessions):
    exam_text = (
        "[P.1]\n"
        "一、选择题\n"
        "1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红，第二次为红的概率是？\n"
        "A. 1/2\nB. 3/5\nC. 2/5\nD. 3/4\n"
        "2. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，第一次不看颜色，第二次为红的概率是？\n"
        "A. 1/2\nB. 3/5\nC. 2/5\nD. 3/4\n"
        "[P.2]\n"
        "3. 如图所示，根据电路图求节点 A 的电流。\n"
    )
    answer_text = "参考答案\n1-2 A B\n3. 2A\n"

    async with e2e_sessions.begin() as db:
        exam_mat = Material(
            user_id=1,
            title="考研概率 / 2024概率真题.pdf",
            file_type="pdf",
            doc_role="exam",
            content=exam_text,
        )
        ans_mat = Material(
            user_id=1,
            title="考研概率 / 2024概率真题答案解析.pdf",
            file_type="pdf",
            doc_role="reference",
            content=answer_text,
        )
        db.add_all([exam_mat, ans_mat])
        await db.flush()
        exam_id = int(exam_mat.id)

    async def _override_db():
        async with e2e_sessions() as db:
            yield db
            await db.commit()

    async def _override_user():
        async with e2e_sessions() as db:
            return await db.scalar(select(User).where(User.id == 1))

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_user] = _override_user
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1) Tier 0 sync via mounted router (pairs cross-file answers + tags visual page_image_refs)
            r_sync = await client.post(
                f"/api/question-distillation/materials/{exam_id}/sync",
                json={"run_tier1": False},
            )
            assert r_sync.status_code == 200
            sync_data = r_sync.json()
            assert sync_data["progress"]["total_indexed"] == 3

            r_list = await client.get(f"/api/question-distillation/materials/{exam_id}/sources")
            assert r_list.status_code == 200
            items = r_list.json()["sources"]
            assert len(items) == 3
            assert items[0]["answer_origin"] == "cross_file_key"
            assert items[0]["official_answer"] == "A"
            assert items[2]["needs_visual"] is True
            assert items[2]["page_image_refs"][0]["page_no"] == 2

            # 2) Cold-start targeted practice plan works cleanly via mounted router
            r_plan = await client.post(
                "/api/question-distillation/practice/plan",
                json={"material_id": exam_id, "target_goal": "第一次不看颜色", "count": 2, "originals_only": True},
            )
            assert r_plan.status_code == 200
            plan = r_plan.json()
            assert len(plan["items"]) == 2
            assert any("不看颜色" in it["stem"] for it in plan["items"])

            # 3) Single-user dispute protects record immediately
            src_id = items[0]["id"]
            r_disp = await client.post(
                f"/api/question-distillation/sources/{src_id}/dispute",
                json={"reason_code": "wrong_answer", "note": "答案应为 1/2 而非 B"},
            )
            assert r_disp.status_code == 200
            assert r_disp.json()["dispute_state"] == "disputed"

            # 4) Deleting the material cascades QuestionSource & QuestionAnalysis with zero orphans
            async with e2e_sessions.begin() as db:
                with patch("app.services.material_service.delete_material_assets", return_value=None):
                    deleted = await MaterialService(db).delete_material(exam_id, 1)
                assert deleted is True

            async with e2e_sessions() as db:
                rem_src = await db.scalar(
                    select(func.count(QuestionSource.id)).where(
                        QuestionSource.user_id == 1, QuestionSource.source_id == exam_id,
                    )
                )
                rem_ana = await db.scalar(select(func.count(QuestionAnalysis.id)))
                assert rem_src == 0 and rem_ana == 0
    finally:
        app.dependency_overrides.clear()
