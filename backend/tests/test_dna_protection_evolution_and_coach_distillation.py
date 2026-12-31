"""Tests for manual-edit overwrite protection, DNA positive growth evolution, and coach distillation tools."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.agent import AgentJob
from app.models.chat import ChatConversation, ChatMessage
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.question import Question, WrongQuestion
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services import tool_registry
from app.services.chat_tool_dispatch import lesson_tools
from app.services.coach_omniscient_tools import (
    OMNISCIENT_READ_TOOL_NAMES,
    OMNISCIENT_WRITE_DRAFT_INTENTS,
    execute_omniscient_read_tool,
    execute_omniscient_write_draft,
)
from app.services.exam_distillation_service import run_exam_distillation
from app.services.folder_distillation_service import folder_scope_key, run_folder_distillation
from app.services.learner_dna_distillation_service import (
    _collect_learner_snapshot,
    get_learner_dna,
    revert_learner_dna,
    run_learner_dna_distillation,
    update_learner_dna,
)
from app.services.material_distillation_service import (
    EXTRACTOR_VERSION,
    content_hash,
    run_book_distillation,
    run_chapter_distillation,
    run_document_distillation,
)
from app.utils.utc import utc_now_db


class _FakeProvider:
    model = "fake-test-model"

    def __init__(self, reply_payload: dict):
        self.reply_payload = reply_payload
        self.calls: list[dict] = []

    async def chat(self, messages, system_prompt=None, **kwargs):
        self.calls.append({"messages": messages, "system_prompt": system_prompt, "kwargs": kwargs})
        return json.dumps(self.reply_payload, ensure_ascii=False)


class _ExplodingProvider:
    model = "must-not-be-called"

    def __init__(self):
        self.calls = 0

    async def chat(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("LLM provider must NEVER be called when human_confirmed protection skips")


@pytest_asyncio.fixture
async def db_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="alice", email="alice@example.com", hashed_password="x"))
        db.add(User(id=2, username="bob", email="bob@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


async def _seed_turns(db, user_id: int, count: int = 9, now: datetime | None = None) -> None:
    ts = now or utc_now_db()
    conv = ChatConversation(user_id=user_id, title="learning session")
    db.add(conv)
    await db.flush()
    for i in range(count):
        db.add(ChatMessage(
            conversation_id=conv.id,
            role="user",
            content=f"这是第 {i + 1} 轮实质学习提问，帮我拆解这个概念的适用前提和反例边界。",
            created_at=ts - timedelta(minutes=count - i),
        ))
    await db.flush()


@pytest.mark.asyncio
async def test_dna_manual_edits_are_preserved_across_silent_refresh_and_revert(db_env):
    now = utc_now_db()
    async with db_env() as db:
        await _seed_turns(db, 1, count=10, now=now)
        # Seed initial DNA via user edit of absorption_style and preferred_tone only
        await update_learner_dna(
            db,
            1,
            {
                "absorption_style": "先给直白生活画面再推导公式",
                "voice_and_boundaries": {
                    "preferred_tone": "直接犀利不绕弯",
                    "avoid": ["严禁鸡汤鼓励"],
                    "visual_preference": "多用流程图",
                },
                "recurring_blind_spots": [
                    {"pattern": "做中值定理题容易忽略闭区间端点连续性", "evidence_count": 2, "scope": "高数"}
                ],
                "study_rhythm": "晚上 21:00 后专注",
            },
            now=now - timedelta(hours=10),
        )
        # User edits ONLY preferred_tone in a second update; avoid & visual_preference stay preserved
        res_edit = await update_learner_dna(
            db,
            1,
            {"voice_and_boundaries": {"preferred_tone": "平实冷静、点到为止"}},
            now=now - timedelta(hours=8),
        )
        await db.commit()

    assert "absorption_style" in res_edit["user_edited_fields"]
    assert "voice_and_boundaries.preferred_tone" in res_edit["user_edited_fields"]
    assert res_edit["dna"]["voice_and_boundaries"]["preferred_tone"] == "平实冷静、点到为止"
    assert res_edit["dna"]["voice_and_boundaries"]["avoid"] == ["严禁鸡汤鼓励"]

    # Now silent AI refresh tries to overwrite EVERY field including absorption_style & preferred_tone,
    # while legitimately retiring the old blind spot (positive growth!).
    provider = _FakeProvider({
        "absorption_style": "AI 试图覆写的风格（绝不能生效）",
        "voice_and_boundaries": {
            "preferred_tone": "AI 试图覆写的语气（绝不能生效）",
            "avoid": ["AI 试图覆盖的禁区"],
            "visual_preference": "AI 试图覆盖的视觉偏好",
        },
        "recurring_blind_spots": [],
        "mental_model_shifts": [],
        "study_rhythm": "AI 试图覆盖的作息",
        "calibration_shots": [{"good_example": "先抛出最小反例再归纳定理", "bad_example": "直接照念定义"}],
        "honest_limits": ["仅覆盖近期高数互动"],
    })
    outcome = await run_learner_dna_distillation(
        db_env,
        1,
        now=now,
        provider_override=provider,
        force=True,
    )
    assert outcome["status"] == "completed"
    assert "absorption_style" in outcome["preserved_user_fields"]
    assert "voice_and_boundaries.preferred_tone" in outcome["preserved_user_fields"]

    # Check LLM prompt received user_locked_fields awareness
    assert len(provider.calls) == 1
    prompt_user_msg = provider.calls[0]["messages"][0]["content"]
    assert "user_locked_fields" in prompt_user_msg

    # Verify DB: user-edited fields survived untouched; untouched field (calibration_shots) updated!
    async with db_env() as db:
        live = await get_learner_dna(db, 1)
        assert live is not None
        assert live["dna"]["absorption_style"] == "先给直白生活画面再推导公式"
        assert live["dna"]["voice_and_boundaries"]["preferred_tone"] == "平实冷静、点到为止"
        assert live["dna"]["voice_and_boundaries"]["avoid"] == ["严禁鸡汤鼓励"]
        assert live["dna"]["study_rhythm"] == "晚上 21:00 后专注"
        assert live["dna"]["calibration_shots"][0]["good_example"] == "先抛出最小反例再归纳定理"
        assert live["confirmed_by"] == "user"

        # Lossless revert restores prior snapshot and edit tracking
        reverted = await revert_learner_dna(db, 1, now=now + timedelta(minutes=1))
        await db.commit()
        assert reverted is not None
        assert reverted["dna"]["calibration_shots"] == []
        assert "absorption_style" in reverted["user_edited_fields"]


@pytest.mark.asyncio
async def test_dna_snapshot_splits_mastered_mistakes_and_ingests_positive_growth(db_env):
    now = utc_now_db()
    async with db_env() as db:
        await _seed_turns(db, 1, count=9, now=now)
        mat = Material(user_id=1, title="高数第6讲", file_type="md", content="中值定理正文内容" * 20)
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="罗尔定理", content="闭区间连续开区间可导" * 20, order_index=1)
        db.add(ch)
        await db.flush()
        q_old = Question(user_id=1, chapter_id=ch.id, content="已攻克的端点连续性题", answer="A")
        q_active = Question(user_id=1, chapter_id=ch.id, content="尚未攻克的柯西配对题", answer="B")
        db.add_all([q_old, q_active])
        await db.flush()
        db.add_all([
            WrongQuestion(
                user_id=1,
                question_id=q_old.id,
                knowledge_point="罗尔端点连续性",
                error_type="condition_miss",
                mastery_status="mastered",
                wrong_count=3,
                last_wrong_at=now - timedelta(days=5),
            ),
            WrongQuestion(
                user_id=1,
                question_id=q_active.id,
                knowledge_point="柯西辅助函数配对",
                error_type="method_select",
                mastery_status="reviewing",
                wrong_count=2,
                last_wrong_at=now - timedelta(days=1),
            ),
        ])
        goal = Goal(user_id=1, title="高数一轮", status="active")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title="中值定理复测", status="pending")
        db.add(task)
        await db.flush()
        ev = OutputEvaluation(user_id=1, task_id=task.id, material_id=mat.id, score=90, verdict="pass")
        db.add(ev)
        await db.flush()
        db.add(OutcomeRetest(
            user_id=1,
            goal_id=goal.id,
            task_id=task.id,
            evaluation_id=ev.id,
            due_date=now.date(),
            mode="goal_based",
            question_text="48h 变式复测：去掉端点连续性条件后罗尔定理是否仍成立？",
            status="passed",
            response_score=100,
            answer_without_hints=True,
            completed_at=now - timedelta(hours=3),
        ))
        await db.commit()

    async with db_env() as db:
        snap = await _collect_learner_snapshot(db, 1, now=now, force=True)
        assert snap["eligible"] is True
        prompt_obj = json.loads(snap["prompt_input"])
        # Active wrong questions MUST NOT contain the mastered mistake
        active_kps = [w["knowledge_point"] for w in prompt_obj["wrong_questions"]]
        assert "柯西辅助函数配对" in active_kps
        assert "罗尔端点连续性" not in active_kps
        # Positive growth signals MUST include mastered mistakes & 48h hint-free retest passes
        growth = prompt_obj["positive_growth_signals"]
        overcome_kps = [w["knowledge_point"] for w in growth["overcome_wrong_questions"]]
        assert "罗尔端点连续性" in overcome_kps
        assert len(growth["independent_retest_passes"]) == 1
        assert growth["independent_retest_passes"][0]["score"] == 100


@pytest.mark.asyncio
async def test_material_distillation_human_confirmed_is_protected_from_silent_runs(db_env):
    now = utc_now_db()
    ch_text = "拉格朗日中值定理要求函数在闭区间上连续、开区间内可导，是导数与函数增量的核心桥梁。" * 8
    doc_text = "这是一份完整的系统架构说明文档，覆盖状态隔离、幂等同步、事件投影与回滚边界设计细节。" * 8
    exam_text = "1. 设 f(x) 在 [a,b] 连续，在 (a,b) 可导，证明存在 c 满足 f'(c)=(f(b)-f(a))/(b-a)。\n" * 6
    async with db_env() as db:
        m_book = Material(user_id=1, title="数学 / 高数精讲", file_type="pdf", content=ch_text)
        m_doc = Material(user_id=1, title="数学 / 架构单篇", file_type="md", content=doc_text)
        m_exam = Material(user_id=1, title="数学 / 2025真题卷", file_type="pdf", content=exam_text, doc_role="exam")
        db.add_all([m_book, m_doc, m_exam])
        await db.flush()
        ch1 = Chapter(material_id=m_book.id, title="第1章", content=ch_text, order_index=1)
        ch2 = Chapter(material_id=m_book.id, title="第2章", content=ch_text + "补充", order_index=2)
        ch3 = Chapter(material_id=m_book.id, title="第3章", content=ch_text + "进阶", order_index=3)
        db.add_all([ch1, ch2, ch3])
        await db.flush()

        # Mark chapter 1, book, doc, exam, and folder as human_confirmed
        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch1.id, scope="chapter",
                scope_key=f"ch:{ch1.id}", source_hash="old_hash_even_if_changed",
                extractor_version=EXTRACTOR_VERSION, status="human_confirmed",
                summary_index="用户亲手修订的第1章骨架", payload_json={"summary_index": "用户亲手修订的第1章骨架", "concepts": [{"title": "罗尔定理", "supports": "用户版"}]},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch2.id, scope="chapter",
                scope_key=f"ch:{ch2.id}", source_hash=content_hash(ch2.content),
                extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                summary_index="ch2", payload_json={"summary_index": "ch2", "concepts": [{"title": "C2", "supports": "S2"}]},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch3.id, scope="chapter",
                scope_key=f"ch:{ch3.id}", source_hash=content_hash(ch3.content),
                extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                summary_index="ch3", payload_json={"summary_index": "ch3", "concepts": [{"title": "C3", "supports": "S3"}]},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, scope="book", scope_key="book",
                source_hash="old_book_hash", extractor_version=EXTRACTOR_VERSION,
                status="human_confirmed", summary_index="用户版全书骨架", payload_json={"summary_index": "用户版全书骨架"},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_doc.id, scope="document", scope_key="doc",
                source_hash="old_doc_hash", extractor_version=EXTRACTOR_VERSION,
                status="human_confirmed", summary_index="用户版单篇骨架", payload_json={"summary_index": "用户版单篇骨架"},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_exam.id, scope="exam", scope_key="exam",
                source_hash="old_exam_hash", extractor_version=EXTRACTOR_VERSION,
                status="human_confirmed", summary_index="用户版试卷攻略", payload_json={"summary_index": "用户版试卷攻略"},
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, scope="folder", scope_key=folder_scope_key("数学"),
                source_hash="old_folder_hash", extractor_version=EXTRACTOR_VERSION,
                status="human_confirmed", summary_index="用户版目录骨架", payload_json={"summary_index": "用户版目录骨架", "folder_path": "数学"},
            ),
        ])
        await db.commit()
        ids = (m_book.id, ch1.id, m_doc.id, m_exam.id)

    exploding = _ExplodingProvider()
    r_ch = await run_chapter_distillation(db_env, 1, ids[0], ids[1], now=now, provider_override=exploding, force=False)
    r_book = await run_book_distillation(db_env, 1, ids[0], now=now, provider_override=exploding, force=False)
    r_doc = await run_document_distillation(db_env, 1, ids[2], now=now, provider_override=exploding, force=False)
    r_exam = await run_exam_distillation(db_env, 1, ids[3], now=now, provider_override=exploding, force=False)
    r_folder = await run_folder_distillation(db_env, 1, "数学", now=now, provider_override=exploding, force=False)

    for res in (r_ch, r_book, r_doc, r_exam, r_folder):
        assert res["status"] == "skipped"
        assert res["reason"] == "human_confirmed_protected"
    assert exploding.calls == 0


@pytest.mark.asyncio
async def test_coach_distillation_read_and_write_tools_and_guardrails(db_env):
    now = utc_now_db()
    async with db_env() as db:
        mat = Material(user_id=1, title="考研数学 / 2025真题卷.pdf", file_type="pdf", content="真题正文" * 30, doc_role="exam", content_status="ready")
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="中值定理", content="中值定理正文" * 30, order_index=1)
        db.add(ch)
        await db.flush()
        distill = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            chapter_id=ch.id,
            scope="chapter",
            scope_key=f"ch:{ch.id}",
            source_hash=content_hash(ch.content),
            extractor_version=EXTRACTOR_VERSION,
            status="auto_verified",
            summary_index="原始自动提炼摘要",
            payload_json={
                "summary_index": "原始自动提炼摘要",
                "concepts": [
                    {"title": "罗尔定理", "supports": "原结论", "does_not_establish": ["不能反推单调"]},
                ],
            },
        )
        db.add(distill)

        q_row = Question(user_id=1, chapter_id=ch.id, content="设 f 在 [0,1] 连续，求导数零点存在性。", answer="证明略")
        db.add(q_row)
        await db.flush()
        src_pub = QuestionSource(
            user_id=1,
            source_id=mat.id,
            chapter_id=ch.id,
            source_kind="exam",
            source_revision="rev1",
            item_no="1",
            locator="q1",
            part_path="",
            stem="设 f 在 [0,1] 连续，求导数零点存在性。",
            question_id=q_row.id,
            usability_level="practice",
            dispute_state="none",
            item_revision="irev1",
            is_active=True,
        )
        src_reserved = QuestionSource(
            user_id=1,
            source_id=mat.id,
            chapter_id=ch.id,
            source_kind="exam",
            source_revision="rev1",
            item_no="2",
            locator="q2",
            part_path="",
            stem="48h 独立复测秘密保留题（严禁泄露）",
            usability_level="reserved",
            dispute_state="none",
            item_revision="irev1",
            is_active=True,
        )
        db.add_all([src_pub, src_reserved])
        await db.flush()
        db.add(QuestionAnalysis(
            user_id=1,
            question_source_id=src_pub.id,
            item_revision="irev1",
            tier="tier1_scan",
            analyzer_version="v1",
            status="ready",
            usability_level="practice",
            capability_tag="罗尔定理构造辅助函数",
            structural_signature="闭区间连续+端点等值",
            payload_json={"typical_condition_flip": "去掉闭区间端点连续性"},
        ))
        wq = WrongQuestion(user_id=1, question_id=q_row.id, knowledge_point="罗尔定理", mastery_status="unmastered")
        goal = Goal(user_id=1, title="高数核心突破", deadline=date(2026, 12, 31), status="active")
        db.add_all([wq, goal])
        await db.commit()
        ids = (mat.id, ch.id, src_pub.id, src_reserved.id, wq.id, goal.id)

    # 1. Progressive disclosure & independent_check hard block
    all_enabled = {**tool_registry.COACH_READ_TOOLS, **tool_registry.COACH_DRAFT_TOOLS}
    assert "inspect_question_distillation" in OMNISCIENT_READ_TOOL_NAMES
    assert {"update_material_distillation", "report_question_dispute", "update_goal"} <= OMNISCIENT_WRITE_DRAFT_INTENTS
    assert lesson_tools(all_enabled, {"teaching_move": "independent_check", "allow_questions": False}) == {}

    surf_map = tool_registry.build_progressive_tool_surface(all_enabled, message="帮我看看这本真题的高频考法图谱")
    assert "inspect_question_distillation" in surf_map.initial_tools
    surf_dispute = tool_registry.build_progressive_tool_surface(all_enabled, message="这道题答案错了，我有另一种解法，帮我标记争议题")
    assert "report_question_dispute" in surf_dispute.initial_tools
    surf_distill = tool_registry.build_progressive_tool_surface(all_enabled, message="帮我修订一下这一章的蒸馏知识卡")
    assert "update_material_distillation" in surf_distill.initial_tools
    surf_goal = tool_registry.build_progressive_tool_surface(all_enabled, message="帮我把学习目标截止日期推迟两周")
    assert "update_goal" in surf_goal.initial_tools

    async with db_env() as db:
        # 2. Read tool: sources & pattern_map MUST hide reserved question; detail refuses reserved
        src_res = await execute_omniscient_read_tool(db, 1, "inspect_question_distillation", {"mode": "sources", "material_id": ids[0]})
        assert src_res["returned_count"] == 1
        assert src_res["items"][0]["question_source_id"] == ids[2]

        reserved_detail = await execute_omniscient_read_tool(db, 1, "inspect_question_distillation", {"mode": "detail", "question_source_id": ids[3]})
        assert reserved_detail["error"] == "reserved_question_protected"

        map_res = await execute_omniscient_read_tool(db, 1, "inspect_question_distillation", {"mode": "pattern_map", "material_id": ids[0]})
        assert map_res["mode"] == "pattern_map"
        assert map_res["total_patterns"] >= 1
        assert "秘密保留题" not in json.dumps(map_res, ensure_ascii=False)

        # 3. Write draft: edit material distillation -> locks human_confirmed, refuses non-override redistill, supports revert
        edit_res = await execute_omniscient_write_draft(db, 1, "update_material_distillation", {
            "action": "edit",
            "material_id": ids[0],
            "chapter_id": ids[1],
            "summary_index": "人工修订版摘要",
            "concept_updates": [{"title": "罗尔定理", "core_intuition": "端点同高必有水平切线"}],
        })
        assert edit_res["status"] == "updated"
        assert edit_res["status"] != "failed"
        assert edit_res["summary_index"] == "人工修订版摘要"

        with pytest.raises(HTTPException) as exc_conflict:
            await execute_omniscient_write_draft(db, 1, "update_material_distillation", {
                "action": "redistill",
                "material_id": ids[0],
                "chapter_id": ids[1],
                "override_human_confirmed": False,
            })
        assert exc_conflict.value.status_code == 409

        queue_res = await execute_omniscient_write_draft(db, 1, "update_material_distillation", {
            "action": "redistill",
            "material_id": ids[0],
            "chapter_id": ids[1],
            "override_human_confirmed": True,
        })
        assert queue_res["status"] == "queued"
        queued_job = await db.scalar(select(AgentJob).where(AgentJob.user_id == 1, AgentJob.task == "distill_chapter"))
        assert queued_job is not None and queued_job.payload.get("force") is True

        revert_res = await execute_omniscient_write_draft(db, 1, "update_material_distillation", {
            "action": "revert",
            "material_id": ids[0],
            "chapter_id": ids[1],
        })
        assert revert_res["status"] == "reverted"
        assert revert_res["summary_index"] == "原始自动提炼摘要"

        # 4. Write draft: report_question_dispute isolates source & retracts polluted WrongQuestion
        dispute_res = await execute_omniscient_write_draft(db, 1, "report_question_dispute", {
            "question_source_id": ids[2],
            "reason_code": "wrong_answer",
            "note": "官方答案漏了端点分类讨论",
            "alternative_solution": "用构造辅助函数 g(x)=e^x f(x) 直接证",
        })
        assert dispute_res["status"] == "updated"
        assert dispute_res["retracted_wrong_questions"] == 1
        wq_after = await db.get(WrongQuestion, ids[4])
        assert wq_after is not None and wq_after.retracted_at is not None

        # 5. Write draft: update_goal updates deadline/status cleanly
        goal_res = await execute_omniscient_write_draft(db, 1, "update_goal", {
            "goal_id": ids[5],
            "title": "高数一轮冲刺",
            "deadline": "2027-01-15",
            "status": "paused",
            "plan_study_days_per_week": 5,
        })
        assert goal_res["status"] == "updated"
        assert goal_res["title"] == "高数一轮冲刺"
        assert goal_res["deadline"] == "2027-01-15"
        assert goal_res["goal_status"] == "paused"
        await db.commit()
