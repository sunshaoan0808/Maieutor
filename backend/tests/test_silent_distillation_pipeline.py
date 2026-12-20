"""End-to-end tests for Maieutor 3-Stage Silent Distillation:
Stage 1: Learner DNA silent distillation, min-turn guard, anti-spoiler independent mode,
         user edit + lossless revert, and portable SKILL.md export.
Stage 2: MaterialDistillation migration/model, conclusion-overreach guard ("至少" vs "恰好"),
         lazy PDF V2 sync fix, chapter lazy distillation, book skeleton synthesis,
         and shared chapter_lesson + chapter_quiz_service consumer.
Stage 3: Full headerless 21-item exam splitting (no 1,200-char truncation),
         cross-paper playbook distillation, and strict no-official-key auto-grading guard.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.config import settings
from app.database import Base, _configure_sqlite_connection
from app.models.agent import AgentJob
from app.models.chat import ChatConversation, ChatMessage
from app.models.knowledge import KnowledgeSourceRevision, KnowledgeUnit
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.memory import UserMemory
from app.models.question import Question
from app.models.user import User
from app.schemas.knowledge_extraction import KnowledgeExtractionResult
from app.services.chapter_quiz_service import get_sibling_exam_reference
from app.services.exam_distillation_service import (
    run_exam_distillation,
    split_exam_items,
)
from app.services.knowledge_extraction_service import ground_extraction_result
from app.services.knowledge_source_service import register_material_source
from app.services.learner_dna_distillation_service import (
    build_learner_dna_prompt_block,
    export_learner_dna_skill_md,
    get_learner_dna,
    render_learner_dna_prompt,
    revert_learner_dna,
    run_learner_dna_distillation,
    update_learner_dna,
)
from app.services.material_distillation_service import (
    content_hash,
    export_material_distillation_skill_md,
    get_verified_book_distillation,
    get_verified_chapter_distillation,
    has_conclusion_overreach,
    queue_book_background_chapters,
    queue_chapter_distillation,
    run_book_distillation,
    run_chapter_distillation,
    verify_chapter_distillation,
)
from app.services.material_service import MaterialService
from app.utils.utc import utc_now_db

from tests.test_chapter_prep import env  # noqa: F401 - pytest fixture

NOW = datetime(2026, 12, 20, 10, 0, 0)


class _StubChatProvider:
    def __init__(self, reply_obj: dict) -> None:
        self.model = "stub-distill-model"
        self._reply_obj = reply_obj
        self.calls: list[dict] = []

    async def chat(self, messages, system_prompt=None, temperature=None, max_tokens=None):
        self.calls.append({"messages": messages, "system_prompt": system_prompt, "max_tokens": max_tokens})
        return json.dumps(self._reply_obj, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Stage 1: Learner DNA Silent Distillation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage1_learner_dna_threshold_distill_antispoyer_revert_and_export(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'dna.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with sessions.begin() as db:
            user = User(id=1, username="alice", email="alice@test.invalid", hashed_password="x")
            db.add(user)
            await db.flush()
            conv = ChatConversation(id=1, user_id=1, title="Study")
            db.add(conv)
            await db.flush()
            # Only 3 turns -> below threshold (MIN_SUBSTANTIVE_USER_TURNS = 8), must abstain!
            for i in range(3):
                db.add(ChatMessage(
                    conversation_id=1, role="user", status="completed",
                    content=f"这是第 {i + 1} 轮比较完整的学习提问内容",
                    created_at=NOW - timedelta(minutes=20 - i),
                ))

        provider = _StubChatProvider({
            "absorption_style": "先给生活类比和反例建立直觉，再进入数学推导。",
            "voice_and_boundaries": {
                "preferred_tone": "精炼直接，先讲结论再展开",
                "avoid": ["堆砌术语", "空洞鼓励"],
                "visual_preference": "碰到函数先给一个小示意图帮助理解",
            },
            "recurring_blind_spots": [
                {"pattern": "容易漏查闭区间连续性前提", "evidence_count": 3, "scope": "微积分"}
            ],
            "study_rhythm": "晚间 20:00-22:00 适合 35 分钟长专注块",
            "calibration_shots": [
                {"good_example": "用现金流方向举例区分资产与负债后秒懂", "bad_example": "先列三段会计定义"}
            ],
            "honest_limits": ["仅覆盖近期已记录学科，不代表未学领域水平"],
        })

        # Sparse turns -> silently skipped with 0 model calls
        res_sparse = await run_learner_dna_distillation(sessions, 1, now=NOW, provider_override=provider)
        assert res_sparse["status"] == "skipped"
        assert res_sparse["reason"] == "insufficient_turns"
        assert len(provider.calls) == 0

        # Add 6 more substantive turns + a style memory -> crosses threshold
        async with sessions.begin() as db:
            for i in range(6):
                db.add(ChatMessage(
                    conversation_id=1, role="user", status="completed",
                    content=f"请先举一个生活中的直观类比再解释第 {i + 4} 个概念",
                    created_at=NOW - timedelta(minutes=10 - i),
                ))
            db.add(UserMemory(
                user_id=1, memory_key="style_pref", memory_value="喜欢先看图和类比，讨厌长篇套话",
                category="style", review_status="staged", status="active",
            ))

        res_ok = await run_learner_dna_distillation(sessions, 1, now=NOW, provider_override=provider)
        assert res_ok["status"] == "completed"
        assert res_ok["version"] == 1
        assert len(provider.calls) == 1

        # Verify prompt rendering: normal includes visual preference & shots; independent strips both!
        async with sessions() as db:
            dna_info = await get_learner_dna(db, 1)
            assert dna_info is not None
            normal_prompt = await build_learner_dna_prompt_block(db, 1, independent=False)
            independent_prompt = await build_learner_dna_prompt_block(db, 1, independent=True)
            assert "碰到函数先给一个小示意图" in normal_prompt
            assert "用现金流方向举例" in normal_prompt
            assert "不做死字数限制" in normal_prompt
            assert "拆成一段一段来学" in normal_prompt
            assert "碰到函数先给一个小示意图" not in independent_prompt
            assert "用现金流方向举例" not in independent_prompt
            assert "不提前泄露核心术语" in independent_prompt
            assert "精炼直接" in independent_prompt  # Non-spoiler tone preserved

            # Export portable SKILL.md
            skill_md = export_learner_dna_skill_md(dna_info["dna"], label="alice-learning-dna")
            assert "name: alice-learning-dna" in skill_md
            assert "诚实边界" in skill_md

        # User edit + lossless revert
        async with sessions.begin() as db:
            edited = await update_learner_dna(db, 1, {"absorption_style": "更喜欢先看反例再看定理"})
            assert edited["dna"]["absorption_style"] == "更喜欢先看反例再看定理"
            assert edited["can_revert"] is True
        async with sessions.begin() as db:
            reverted = await revert_learner_dna(db, 1)
            assert reverted is not None
            assert "先给生活类比" in reverted["dna"]["absorption_style"]
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# Stage 2: Conclusion Overreach Guard, Chapter & Book Distillation, Lazy PDF Sync
# ---------------------------------------------------------------------------


def test_stage2_conclusion_overreach_guard_blocks_overclaim_but_allows_questions():
    quote = "若函数在闭区间上连续，且两端函数值异号，开区间内至少有一个零点。"
    assert not has_conclusion_overreach(quote, "开区间内至少有一个零点")
    assert has_conclusion_overreach(quote, "开区间内恰好有一个零点")
    assert has_conclusion_overreach(quote, "说明为什么开区间内恰好有一个零点")
    assert not has_conclusion_overreach(quote, "为什么不能推出开区间内恰好有一个零点？")
    assert not has_conclusion_overreach(quote, "仅凭这两个条件无法断言零点唯一")

    # Verify knowledge_extraction_service.ground_extraction_result shares the same guard!
    ok_res = ground_extraction_result(
        quote,
        KnowledgeExtractionResult.model_validate({
            "claims": [{
                "local_id": "c1",
                "statement": "若函数在闭区间上连续，且两端函数值异号，开区间内至少有一个零点。",
                "claim_kind": "principle",
                "evidence": [{"quote": quote}],
                "confidence": 0.9,
            }]
        }),
    )
    assert len(ok_res.claims) == 1

    bad_res = ground_extraction_result(
        quote,
        KnowledgeExtractionResult.model_validate({
            "claims": [{
                "local_id": "c2",
                "statement": "若函数在闭区间上连续，且两端函数值异号，开区间内恰好有一个零点。",
                "claim_kind": "principle",
                "evidence": [{"quote": quote}],
                "confidence": 0.9,
            }]
        }),
    )
    assert len(bad_res.claims) == 0


@pytest.mark.asyncio
async def test_stage2_chapter_and_book_distillation_and_shared_lookup(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ch_distill.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        ch1_text = (
            "零点存在性定理：若函数在闭区间 [a,b] 上连续，且两端函数值异号，开区间 (a,b) 内至少有一个零点。"
            "注意，若缺少连续性前提，分段跳跃函数即使两端异号也可能没有零点。"
        )
        ch2_text = (
            "介值定理：连续函数在闭区间上能够取到端点函数值之间的任意实数。"
            "该结论同样要求整个闭区间连续，不能由离散点推得。"
        )
        ch3_text = (
            "单调性与零点唯一性：若函数在区间上严格单调且存在零点，则该零点在区间内是唯一的。"
            "单调性补充了零点存在性定理无法单独保证的唯一性。"
        )
        async with sessions.begin() as db:
            db.add(User(id=1, username="bob", email="bob@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="高等数学/微积分讲义", content=ch1_text, file_type="md"))
            await db.flush()
            db.add_all([
                Chapter(id=1, material_id=1, title="第一章 零点定理", order_index=1, content=ch1_text, page_start=1),
                Chapter(id=2, material_id=1, title="第二章 介值定理", order_index=2, content=ch2_text, page_start=5),
                Chapter(id=3, material_id=1, title="第三章 单调与唯一性", order_index=3, content=ch3_text, page_start=9),
            ])

        # Provider returns 1 valid concept + 1 overreaching concept ("恰好有一个零点") -> overreach filtered out!
        p1 = _StubChatProvider({
            "summary_index": "零点存在性定理要求闭区间连续与端点异号，仅保证存在不保证唯一。",
            "concepts": [
                {
                    "title": "零点存在性定理",
                    "quote": "若函数在闭区间 [a,b] 上连续，且两端函数值异号，开区间 (a,b) 内至少有一个零点。",
                    "requires": ["闭区间连续", "两端函数值异号"],
                    "supports": "开区间内至少有一个零点",
                    "does_not_establish": ["零点唯一", "不连续时一定无零点"],
                    "counterexample": {"text": "f(x)=x^3-x 在 [-2,2] 有 3 个零点", "origin": "model_derived"},
                    "probe": "仅知道 f(-1)=-2 且 f(1)=3 能否直接用零点定理？",
                    "rubric": "必须指出缺少闭区间连续性前提",
                },
                {
                    "title": "错误过度推断样例",
                    "quote": "若函数在闭区间 [a,b] 上连续，且两端函数值异号，开区间 (a,b) 内至少有一个零点。",
                    "requires": ["闭区间连续"],
                    "supports": "开区间内恰好有一个零点",
                    "does_not_establish": [],
                },
            ],
        })
        r1 = await run_chapter_distillation(sessions, 1, 1, 1, now=NOW, provider_override=p1)
        assert r1["status"] == "completed"
        assert r1["verified_status"] == "auto_verified"
        assert r1["concepts"] == 1  # Overreaching claim dropped!

        # Verify shared lookup honors source_hash strictly
        async with sessions() as db:
            found = await get_verified_chapter_distillation(db, 1, 1, expected_source_hash=content_hash(ch1_text))
            assert found is not None
            assert found["concepts"][0]["title"] == "零点存在性定理"
            stale = await get_verified_chapter_distillation(db, 1, 1, expected_source_hash="stale-hash")
            assert stale is None

        # Distill chapters 2 & 3 -> auto-enqueues book distillation!
        p2 = _StubChatProvider({
            "summary_index": "介值定理保证连续函数覆盖两端之间的全部取值。",
            "concepts": [{
                "title": "介值定理",
                "quote": "连续函数在闭区间上能够取到端点函数值之间的任意实数。",
                "requires": ["闭区间连续"],
                "supports": "取到端点间任意实数",
                "does_not_establish": ["离散函数成立"],
            }],
        })
        p3 = _StubChatProvider({
            "summary_index": "严格单调性将零点存在性加强为零点唯一性。",
            "concepts": [{
                "title": "零点唯一性",
                "quote": "若函数在区间上严格单调且存在零点，则该零点在区间内是唯一的。",
                "requires": ["严格单调", "存在零点"],
                "supports": "零点唯一",
                "does_not_establish": ["单调本身保证存在零点"],
            }],
        })
        assert (await run_chapter_distillation(sessions, 1, 1, 2, now=NOW, provider_override=p2))["status"] == "completed"
        assert (await run_chapter_distillation(sessions, 1, 1, 3, now=NOW, provider_override=p3))["status"] == "completed"

        async with sessions() as db:
            book_job = await db.scalar(select(AgentJob).where(AgentJob.task == "distill_book"))
            assert book_job is not None

        p_book = _StubChatProvider({
            "summary_index": "全书以连续性为主线，区分存在性结论与单调性带来的唯一性结论。",
            "mental_models": [{
                "name": "存在性与唯一性分离模型",
                "mechanism": "先查连续与符号判存在，再查单调判唯一",
                "when_to_use": "判断方程根个数时",
                "pitfalls": ["把至少一个误当成恰好一个"],
            }],
            "concept_chain": ["闭区间连续", "零点存在性", "严格单调", "零点唯一性"],
            "honest_limits": ["仅覆盖前三章连续与零点内容"],
        })
        r_book = await run_book_distillation(sessions, 1, 1, now=NOW, provider_override=p_book)
        assert r_book["status"] == "completed"

        async with sessions() as db:
            book = await get_verified_book_distillation(db, 1, 1)
            assert book is not None
            md = export_material_distillation_skill_md("微积分讲义", book_distill=book, chapter_distills=[found])
            assert "存在性与唯一性分离模型" in md
            assert "不可过度推断" in md
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stage2_lazy_pdf_completion_syncs_v2_knowledge_and_queues_distillation(env, monkeypatch):
    monkeypatch.setattr(settings, "KNOWLEDGE_V2_ENABLED", True)
    monkeypatch.setattr(settings, "KNOWLEDGE_LLM_EXTRACTION_ENABLED", False)

    async with env.factory.begin() as db:
        rev1 = await register_material_source(db, user_id=env.uid, material_id=env.mid)
        rev1_id = rev1.id

    # Hydrate all lazy chapters via real MaterialService.ensure_chapter_content
    for ch_id in env.chapters:
        async with env.factory() as db:
            await MaterialService(db).ensure_chapter_content(env.mid, ch_id, user_id=env.uid)

    # V2 knowledge revision must now have advanced automatically and contain chapter 3's unique text!
    async with env.factory() as db:
        current_rev = await db.scalar(
            select(KnowledgeSourceRevision).where(KnowledgeSourceRevision.status == "current")
        )
        assert current_rev is not None
        assert current_rev.id != rev1_id
        units = list((await db.scalars(
            select(KnowledgeUnit).where(KnowledgeUnit.source_revision_id == current_rev.id)
        )).all())
        assert any("uniquechapter3" in (u.text or "") for u in units)

        # Silent chapter distillation jobs should also be enqueued automatically
        distill_jobs = list((await db.scalars(
            select(AgentJob).where(AgentJob.agent == "chapter_distill", AgentJob.status == "pending")
        )).all())
        assert len(distill_jobs) >= 1


# ---------------------------------------------------------------------------
# Stage 3: Full Exam Item Splitting, Relevance Retrieval & Playbook Distillation
# ---------------------------------------------------------------------------


def test_stage3_exam_splitter_handles_21_headerless_items_without_truncation():
    # Exact scenario from ME-蒸馏样例与验证.md Section 5: 20 derivative items + Q21 zero-theorem item, NO "习题" heading!
    lines = [
        f"{i}. 求复合多项式函数 f(x) = x^{i + 1} + {i}x^2 - 3x + 1 在 x=1 处的一阶导数值、二阶导数值并写出完整求导步骤？"
        for i in range(1, 21)
    ]
    q21 = "21. 函数 f 在 [-1,1] 上有定义，f(-1)=-2，f(1)=3。仅凭这些条件，能否用零点定理断定区间内有零点？请说明理由。"
    paper = "\n".join(lines + [q21])
    assert len(paper) > 1200  # Exceeds old 1,200-char truncation cap!

    items = split_exam_items(paper)
    assert len(items) == 21
    assert items[-1].item_no == "21"
    assert "零点定理" in items[-1].stem
    assert items[-1].answer_origin == "none"
    assert items[-1].needs_review is True  # Blank exam without answer key -> needs_review!


@pytest.mark.asyncio
async def test_stage3_sibling_exam_retrieval_finds_q21_and_respects_no_key_grading_guard(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'exam.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        # Build a 21-item exam where Q21 is at the very end (>1200 chars), plus a second exam with official answers
        filler = "\n".join(
            f"{i}. 求函数 f(x) = x^{i + 1} + {i}x 在 x=1 处的导数值与切线方程？"
            for i in range(1, 21)
        )
        blank_exam_text = (
            filler
            + "\n21. 函数 f 在 [-1,1] 上有定义，f(-1)=-2，f(1)=3。仅凭这些条件，能否用零点定理断定区间内有零点？"
        )
        keyed_exam_text = (
            "[P.1]\n"
            "1. 下列哪个条件是零点存在性定理的必需前提？\n"
            "A. 闭区间连续且两端异号\n"
            "B. 仅端点异号\n"
            "2. 如图所示曲线在 [-1,1] 上有几个零点？\n"
            "参考答案\n"
            "1. A\n"
            "2. 3\n"
        )
        async with sessions.begin() as db:
            db.add(User(id=1, username="examu", email="examu@test.invalid", hashed_password="x"))
            await db.flush()
            db.add_all([
                Material(id=1, user_id=1, title="高数/教材.md", content="零点定理要求闭区间连续。", doc_role="textbook"),
                Material(id=2, user_id=1, title="高数/2025期末试卷.md", content=blank_exam_text, doc_role="exam", doc_role_source="manual"),
                Material(id=3, user_id=1, title="高数/2024真题含答案.md", content=keyed_exam_text, doc_role="exam", doc_role_source="manual"),
            ])
            await db.flush()
            db.add_all([
                Chapter(id=10, material_id=2, title="空白卷", order_index=1, content=blank_exam_text),
                Chapter(id=11, material_id=3, title="真题卷", order_index=1, content=keyed_exam_text),
            ])

        # Relevance-based sibling retrieval MUST find Q21 even though it's past char 1,200!
        async with sessions() as db:
            ref = await get_sibling_exam_reference(
                db, 1, 1, max_chars=2400, query_text="零点定理 闭区间连续 端点异号",
            )
            assert ref is not None
            assert "零点定理" in ref["excerpt"]
            assert "21." in ref["excerpt"]

        # Distill blank exam -> 0 questions banked into auto-graded Question table!
        p_exam = _StubChatProvider({
            "summary_index": "本卷重点考查求导运算与零点定理前提辨析。",
            "high_freq_topics": [{"topic": "零点存在性前提", "item_nos": ["21"]}],
            "if_then_heuristics": [{
                "trigger": "题干只给区间定义和端点异号问能否用零点定理",
                "strategy": "先核对是否给出闭区间连续性条件",
                "boundary": "缺少连续性时不能用定理，但也不能断言无根",
            }],
            "examiner_traps": ["省略闭区间连续性诱导误用零点定理"],
            "counterfactual_variants": ["把连续曲线换成离散跳跃函数，端点异号但无零点"],
            "item_analyses": [{
                "item_no": "21", "target_concept": "零点存在性定理",
                "given": ["有定义", "端点异号"], "missing": ["闭区间连续"], "trap": "默认连续",
            }],
        })
        r_blank = await run_exam_distillation(sessions, 1, 2, now=NOW, provider_override=p_exam)
        assert r_blank["status"] == "completed"
        assert r_blank["split_items"] == 21
        assert r_blank["banked_questions"] == 0  # Blank exam MUST NOT bank auto-graded keys!

        # Distill keyed exam -> item 1 (clean official key) banked; item 2 ("如图" missing visual) held out!
        r_keyed = await run_exam_distillation(sessions, 1, 3, now=NOW, provider_override=p_exam)
        assert r_keyed["status"] == "completed"
        assert r_keyed["banked_questions"] == 1  # Only item 1; item 2 held out due to "如图"!

        async with sessions() as db:
            banked = list((await db.scalars(select(Question).where(Question.user_id == 1))).all())
            assert len(banked) == 1
            assert banked[0].answer == "A"
            assert "P.1" in (banked[0].explanation or "")
    finally:
        await engine.dispose()


def test_migration_20261220_110_upgrade_downgrade_idempotent(tmp_path):
    """Verify Alembic migration 20261220_110 upgrades, re-runs idempotently, and downgrades cleanly."""
    import importlib.util
    from pathlib import Path
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic" / "versions" / "20261220_110_material_distillations.py"
    )
    spec = importlib.util.spec_from_file_location("mig_110", mig_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)

    eng = sa.create_engine(f"sqlite:///{tmp_path / 'mig110.db'}")
    try:
        with eng.begin() as conn:
            conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            conn.execute(sa.text("CREATE TABLE materials (id INTEGER PRIMARY KEY)"))
            conn.execute(sa.text("CREATE TABLE chapters (id INTEGER PRIMARY KEY)"))
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                mod.upgrade()
                mod.upgrade()  # idempotent
            tables = set(sa.inspect(conn).get_table_names())
            assert "material_distillations" in tables
            with Operations.context(ctx):
                mod.downgrade()
                mod.downgrade()  # idempotent
            tables_after = set(sa.inspect(conn).get_table_names())
            assert "material_distillations" not in tables_after
    finally:
        eng.dispose()


@pytest.mark.asyncio
async def test_stage2_priority_first_and_background_book_sweep(tmp_path):
    """Opening Chapter 3 promotes it to priority=0 ahead of background full-book sweep chapters."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'prio_sweep.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add(User(id=1, username="prio", email="prio@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="教材.pdf", file_type="pdf", content="preview"))
            await db.flush()
            for idx in range(1, 5):
                db.add(Chapter(
                    id=idx, material_id=1, title=f"第{idx}章", order_index=idx,
                    page_start=(idx - 1) * 10 + 1, page_end=idx * 10,
                    content=f"这是第 {idx} 章足够长的正文内容，包含核心定义、定理前提、推理边界与反例示例。" * 2,
                    content_status="ready",
                ))
            await db.flush()
            # 1) Background sweep queues all 4 chapters at priority=1 (delayed)
            queued = await queue_book_background_chapters(db, 1, 1, now=NOW)
            assert queued == 4
            # 2) Learner jumps straight to Chapter 3 -> promoted immediately to priority=0 (scheduled_for=NOW)
            promoted = await queue_chapter_distillation(db, 1, 1, 3, priority=0, now=NOW)
            assert promoted is True

        async with sessions() as db:
            jobs = list((await db.scalars(
                select(AgentJob)
                .where(AgentJob.agent == "chapter_distill", AgentJob.status == "pending")
                .order_by(AgentJob.scheduled_for.asc(), AgentJob.created_at.asc())
            )).all())
            assert len(jobs) == 4
            assert jobs[0].payload["chapter_id"] == 3
            assert jobs[0].payload["priority"] == 0
            assert jobs[0].scheduled_for == NOW
            assert jobs[1].scheduled_for > NOW
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_stage2_progress_tracking_book_and_chapters_and_retry(tmp_path):
    """Book-level & chapter-level progress tracks queued/running/completed/scanned and retries cleanly."""
    from app.services.material_distillation_service import (
        get_material_distillation_progress,
        run_book_distillation,
    )

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'progress_track.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add(User(id=1, username="prog", email="prog@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="高等数学.pdf", file_type="pdf", content="preview"))
            await db.flush()
            for idx in range(1, 4):
                db.add(Chapter(
                    id=idx, material_id=1, title=f"第{idx}章 零点与连续", order_index=idx,
                    page_start=(idx - 1) * 10 + 1, page_end=idx * 10,
                    content=(
                        f"第{idx}章：若函数在闭区间上连续，且两端函数值异号，则在开区间内至少有一个零点。"
                        "该定理只保证存在性，不能单独断言唯一性。"
                    ),
                    content_status="ready",
                ))
            db.add(Chapter(
                id=4, material_id=1, title="第4章 扫描附录", order_index=4,
                page_start=31, page_end=40, content="", content_status="scanned",
            ))
            await db.flush()

            # 1) Initial idle snapshot (scanned chapter counted separately, not blocking completion)
            p0 = await get_material_distillation_progress(db, 1, 1)
            assert p0["is_active"] is False
            assert p0["book"]["total_chapters"] == 3
            assert p0["book"]["scanned_chapters"] == 1
            assert p0["book"]["percent"] == 0
            assert p0["book"]["status"] == "idle"
            assert p0["chapters_by_id"]["4"]["status"] == "scanned"
            assert p0["chapters_by_id"]["1"]["status"] == "idle"

            # 2) Queue Chapter 1 at Priority 0 and Chapters 2, 3 at Priority 1
            assert await queue_chapter_distillation(db, 1, 1, 1, priority=0, now=NOW) is True
            assert await queue_book_background_chapters(db, 1, 1, exclude_chapter_ids=(1,), now=NOW) == 2

            p1 = await get_material_distillation_progress(db, 1, 1)
            assert p1["is_active"] is True
            assert p1["book"]["status"] == "queued"
            assert p1["chapters_by_id"]["1"]["status"] == "queued_priority"
            assert p1["chapters_by_id"]["1"]["percent"] == 25
            assert p1["chapters_by_id"]["2"]["status"] == "queued"
            assert p1["chapters_by_id"]["2"]["can_trigger"] is True

            # 3) Simulate Chapter 2 failing and verify force_retry reuses same run_key with zero IntegrityError
            j2 = await db.scalar(
                select(AgentJob).where(AgentJob.user_id == 1, AgentJob.run_key.like("chdistill:1:2:%"))
            )
            assert j2 is not None
            j2.status = "failed"
            await db.flush()
            pf = await get_material_distillation_progress(db, 1, 1)
            assert pf["chapters_by_id"]["2"]["status"] == "failed"
            assert await queue_chapter_distillation(db, 1, 1, 2, priority=0, force_retry=True, now=NOW) is True

        # 4) Run all 3 chapters + book synthesis with a stub provider and verify 100% completion
        fake_ch_payload = {
            "summary_index": "闭区间连续且两端异号推出至少存在一个零点，不能推出唯一零点。",
            "concepts": [{
                "title": "零点存在定理",
                "quote": "若函数在闭区间上连续，且两端函数值异号，则在开区间内至少有一个零点。",
                "requires": ["闭区间上连续", "两端函数值异号"],
                "supports": "开区间内至少存在一个零点",
                "does_not_establish": ["不能断言零点恰好只有一个"],
                "counterexample": {"text": "f(x)=x^3-x 在 [-2,2] 有三个零点", "origin": "model_derived"},
                "probe": "连续且异号能否保证只有一个零点？",
                "rubric": "能指出仅保证存在而不保证唯一",
            }],
        }
        fake_book_payload = {
            "summary_index": "全书围绕连续性、极限存在性与反例辨析展开。",
            "mental_models": [{"name": "存在性 vs 唯一性", "mechanism": "存在定理不自动给唯一性", "when_to_use": "判断零点个数", "pitfalls": ["把至少当成恰好"]}],
            "concept_chain": ["连续 -> 零点存在 -> 单调性补充唯一性"],
            "honest_limits": ["仅覆盖文本章节"],
        }

        for cid in (1, 2, 3):
            res = await run_chapter_distillation(
                sessions, 1, 1, cid,
                now=NOW,
                provider_override=_StubChatProvider(fake_ch_payload),
                force=True,
            )
            assert res["status"] == "completed"
        book_res = await run_book_distillation(
            sessions, 1, 1,
            now=NOW,
            provider_override=_StubChatProvider(fake_book_payload),
            force=True,
        )
        assert book_res["status"] == "completed"

        async with sessions() as db:
            p_done = await get_material_distillation_progress(db, 1, 1)
            assert p_done["book"]["distilled_chapters"] == 3
            assert p_done["book"]["total_chapters"] == 3
            assert p_done["book"]["book_synthesis_status"] == "ready"
            assert p_done["book"]["percent"] == 100
            assert p_done["book"]["status"] == "completed"
            assert p_done["chapters_by_id"]["1"]["status"] == "completed"
            assert p_done["chapters_by_id"]["1"]["percent"] == 100
            assert p_done["chapters_by_id"]["1"]["concepts_count"] == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_system_wide_dynamic_wiring_tool_index_independent_and_note_hints(tmp_path, monkeypatch):
    """Verify read_distilled_knowledge tool, progressive index hint, independent anti-spoiler, and note diagnosis hints."""
    import app.database as dbmod
    from app.services.material_distillation_service import (
        build_distilled_knowledge_index_hint,
        execute_read_distilled_knowledge_tool,
        format_chapter_distillation_for_prompt,
        get_note_diagnosis_distillation_hints,
        run_book_distillation,
    )
    from app.services.tool_registry import COACH_READ_TOOLS, build_progressive_tool_surface

    # 1) Tool registration & contextual promotion
    assert "read_distilled_knowledge" in COACH_READ_TOOLS
    surface = build_progressive_tool_surface(
        COACH_READ_TOOLS,
        message="帮我串一下《深入理解agent》整本书的核心心智模型和命题套路",
    )
    assert "read_distilled_knowledge" in surface.initial_tools

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wiring_test.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dbmod, "async_session_maker", sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add(User(id=1, username="owner", email="owner@test.invalid", hashed_password="x"))
            db.add(User(id=2, username="other", email="other@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=10, user_id=1, title="高等数学.pdf", file_type="pdf", content="zero theorem"))
            db.add(Material(id=11, user_id=1, title="期中真题.md", file_type="md", doc_role="exam", content="1. 测试题"))
            await db.flush()
            for cid in (1, 2, 3):
                db.add(Chapter(
                    id=cid, material_id=10, title=f"第{cid}章 零点定理", order_index=cid,
                    content="若函数在闭区间上连续，且两端函数值异号，则在开区间内至少有一个零点。仅凭此无法断言唯一。",
                    content_status="ready",
                ))
            await db.flush()

            # Empty index before distillation
            assert await build_distilled_knowledge_index_hint(db, 1) == ""

        fake_ch = {
            "summary_index": "零点定理保证存在性，不能推出唯一性。",
            "concepts": [{
                "title": "零点存在定理",
                "quote": "若函数在闭区间上连续，且两端函数值异号，则在开区间内至少有一个零点。",
                "requires": ["闭区间上连续", "两端函数值异号"],
                "supports": "开区间内至少有一个零点",
                "does_not_establish": ["不能断言零点恰好只有一个"],
                "counterexample": {"text": "f(x)=x^3-x 在 [-2,2] 有三个零点", "origin": "model_derived"},
                "probe": "连续且异号能保证唯一零点吗？",
                "rubric": "能明确区分存在与唯一",
            }],
        }
        fake_book = {
            "summary_index": "全书主线强调定理适用前提与反例辨析。",
            "mental_models": [{"name": "存在性 vs 唯一性", "mechanism": "存在不蕴含唯一", "when_to_use": "判零点个数", "pitfalls": ["把至少当恰好"]}],
            "concept_chain": ["连续 -> 零点存在 -> 单调性补充唯一性"],
            "honest_limits": ["未覆盖多元函数情形"],
        }
        for cid in (1, 2, 3):
            await run_chapter_distillation(sessions, 1, 10, cid, now=NOW, provider_override=_StubChatProvider(fake_ch), force=True)
        await run_book_distillation(sessions, 1, 10, now=NOW, provider_override=_StubChatProvider(fake_book), force=True)

        async with sessions() as db:
            # 2) Progressive-disclosure index hint now surfaces the distilled book
            hint = await build_distilled_knowledge_index_hint(db, 1)
            assert "高等数学.pdf" in hint
            assert "read_distilled_knowledge" in hint

            # 3) Anti-spoiler formatting strips counterexample & probe in independent mode
            ch_d = await get_verified_chapter_distillation(db, 1, 1)
            normal_fmt = format_chapter_distillation_for_prompt(ch_d, independent=False)
            indep_fmt = format_chapter_distillation_for_prompt(ch_d, independent=True)
            assert "反例(" in normal_fmt and "辨析追问" in normal_fmt
            assert "反例(" not in indep_fmt and "辨析追问" not in indep_fmt
            assert "不可推出" in indep_fmt and "掌握判定要点" in indep_fmt

            # 4) Note diagnosis hints surface prerequisites & non-overclaim boundaries
            note_hints = await get_note_diagnosis_distillation_hints(
                db, 1, 10, "我的笔记：函数闭区间连续且两端异号，所以区间内恰好有唯一一个零点。"
            )
            assert "不可过度推断" in note_hints and "零点存在定理" in note_hints

        # 5) Coach dynamic read tool works across index / book / chapter and enforces strict owner isolation
        idx_res = await execute_read_distilled_knowledge_tool(1, {"scope": "index"})
        assert idx_res["status"] == "ok" and len(idx_res["materials"]) == 1
        assert idx_res["materials"][0]["has_book_skeleton"] is True

        book_res = await execute_read_distilled_knowledge_tool(1, {"scope": "book", "query": "高等数学"})
        assert book_res["status"] == "ok"
        assert len(book_res["mental_models"]) == 1
        assert len(book_res["concept_chain"]) == 1

        ch_res = await execute_read_distilled_knowledge_tool(1, {"scope": "chapter", "query": "零点定理"})
        assert ch_res["status"] == "ok" and ch_res["concepts"][0]["counterexample"] is not None

        ch_indep = await execute_read_distilled_knowledge_tool(1, {"scope": "chapter", "chapter_id": 1}, independent=True)
        assert ch_indep["status"] == "ok" and "counterexample" not in ch_indep["concepts"][0]

        # Cross-user isolation check
        other_book = await execute_read_distilled_knowledge_tool(2, {"scope": "book", "material_id": 10})
        assert other_book["status"] == "not_found"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_p0_single_document_and_p2_folder_cross_doc_distillation(tmp_path, monkeypatch):
    """Verify zero-chapter single-document distillation, Anki topic boundaries, and folder cross-doc Reduce."""
    import app.database as dbmod
    from app.services.folder_distillation_service import (
        export_folder_distillation_skill_md,
        get_folder_distillation_overview,
        queue_folder_distillation,
        run_folder_distillation,
    )
    from app.services.material_distillation_service import (
        build_distilled_knowledge_index_hint,
        execute_read_distilled_knowledge_tool,
        get_distilled_boundaries_for_topic,
        get_material_distillation_progress,
        run_document_distillation,
    )

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'doc_and_folder.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dbmod, "async_session_maker", sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            db.add(User(id=1, username="u1", email="u1@test.invalid", hashed_password="x"))
            await db.flush()
            # Two zero-chapter single Markdown files inside the same folder: 深入理解agent
            db.add(Material(
                id=21, user_id=1, title="深入理解agent / 01-AI-Agent入门.md", file_type="md",
                content=(
                    "Agent 的核心循环由模型决策、Harness 校验调度和外部工具执行三方分离构成。"
                    "大模型只输出 tool_calls 与 JSON 参数，并不直接执行外部动作。"
                ) * 3,
                content_status="ready",
            ))
            db.add(Material(
                id=22, user_id=1, title="深入理解agent / 02-上下文工程.md", file_type="md",
                content=(
                    "在因果注意力下，任何前部修改都会导致修改点之后的 KV Cache 失效重算。"
                    "因此必须保持稳定前部、动态后置，不能以为语义相同就必然命中前缀缓存。"
                ) * 3,
                content_status="ready",
            ))
            await db.flush()

            # 1) Zero-chapter document is recognized as distillable and queues via queue_book_background_chapters!
            prog0 = await get_material_distillation_progress(db, 1, 21)
            assert prog0["book"]["total_chapters"] == 0
            assert prog0["book"]["can_trigger"] is True
            assert await queue_book_background_chapters(db, 1, 21, initial_delay_seconds=0, now=NOW) == 1
            prog_q = await get_material_distillation_progress(db, 1, 21)
            assert prog_q["is_active"] is True
            assert prog_q["book"]["status"] == "queued"

        fake_doc1 = {
            "summary_index": "Agent 循环严格分离模型决策、Harness 调度与工具执行。",
            "concepts": [{
                "title": "模型决策与Harness职责分离",
                "quote": "大模型只输出 tool_calls 与 JSON 参数，并不直接执行外部动作。",
                "requires": ["具备独立执行层 Harness"],
                "supports": "模型只生成调用请求与参数，校验放行与执行由 Harness 完成",
                "does_not_establish": ["不能推出输出 tool_calls 即表示外部操作已完成"],
                "counterexample": {"text": "参数 schema 校验失败时 Harness 拦截不执行", "origin": "model_derived"},
                "probe": "输出 tool_calls 后外部工具一定被调用了吗？",
                "rubric": "能说明 Harness 负责校验和调度",
            }],
        }
        fake_doc2 = {
            "summary_index": "因果注意力决定前缀修改会破坏后续 KV Cache 复用。",
            "concepts": [{
                "title": "因果注意力前缀依赖",
                "quote": "在因果注意力下，任何前部修改都会导致修改点之后的 KV Cache 失效重算。",
                "requires": ["因果注意力模型", "跨请求 Prompt Cache"],
                "supports": "前部内容稳定且顺序一致才能复用前缀缓存",
                "does_not_establish": ["不能推出语义相同但工具排序改变时仍必然命中缓存"],
                "counterexample": {"text": "首行拼时间戳导致后面 8000 token 全部重算", "origin": "model_derived"},
                "probe": "重排工具列表顺序会影响缓存命中吗？",
                "rubric": "能指出缓存匹配的是序列化后的精确 token 前缀",
            }],
        }
        r1 = await run_document_distillation(sessions, 1, 21, now=NOW, provider_override=_StubChatProvider(fake_doc1), force=True)
        r2 = await run_document_distillation(sessions, 1, 22, now=NOW, provider_override=_StubChatProvider(fake_doc2), force=True)
        assert r1["status"] == "completed" and r2["status"] == "completed"

        # 2) Single-doc progress is now 100%, and Anki/Wrong topic boundary lookup finds its trap!
        async with sessions() as db:
            prog_done = await get_material_distillation_progress(db, 1, 21)
            assert prog_done["book"]["status"] == "completed"
            assert prog_done["book"]["percent"] == 100

            anki_hint = await get_distilled_boundaries_for_topic(db, 1, "KV Cache 前缀缓存与工具排序")
            assert "因果注意力前缀依赖" in anki_hint
            assert "易误推" in anki_hint

            # Queue & check folder overview before synthesis
            f_queued = await queue_folder_distillation(db, 1, "深入理解agent", now=NOW)
            assert f_queued >= 1

        # 3) Run P2 folder cross-document Reduce synthesis
        fake_folder = {
            "summary_index": "本文件夹贯通 Agent 执行循环职责分离与因果注意力前缀缓存两大工程支柱。",
            "mental_models": [{
                "name": "无状态循环 + 稳定前缀协同",
                "mechanism": "Harness 显式维护消息列表并锁死前部静态规则，动态状态追加在后部",
                "when_to_use": "设计多轮工具调用 Agent 时",
                "pitfalls": ["把动态时间戳塞进 system prompt 首行"],
            }],
            "concept_chain": ["三方职责分离 -> 无状态消息显式组装 -> 因果注意力倒逼稳定前部与动态后置"],
            "honest_limits": ["仅覆盖本文件夹已蒸馏两篇文档"],
        }
        f_res = await run_folder_distillation(
            sessions, 1, "深入理解agent", now=NOW, provider_override=_StubChatProvider(fake_folder), force=True
        )
        assert f_res["status"] == "completed"

        async with sessions() as db:
            f_ov = await get_folder_distillation_overview(db, 1, "深入理解agent")
            assert f_ov["ready"] is True
            assert f_ov["progress"]["percent"] == 100
            assert f_ov["progress"]["status"] == "completed"
            md = export_folder_distillation_skill_md(f_ov)
            assert "无状态循环 + 稳定前缀协同" in md
            hint = await build_distilled_knowledge_index_hint(db, 1)
            assert "深入理解agent" in hint

        # 4) Coach read_distilled_knowledge tool serves scope="folder" cleanly!
        tool_f = await execute_read_distilled_knowledge_tool(1, {"scope": "folder", "query": "深入理解agent"})
        assert tool_f["status"] == "ok"
        assert len(tool_f["mental_models"]) == 1
        assert len(tool_f["source_materials"]) == 2
    finally:
        await engine.dispose()

