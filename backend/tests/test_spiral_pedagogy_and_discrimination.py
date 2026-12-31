"""Tests for spiral multi-pass pedagogy, anti-recitation distillation, and high-discrimination quizzes/variants."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.chapter_quiz import ChapterQuizAttempt
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionSource
from app.models.user import User
from app.services.chapter_quiz_ai import generate_quiz
from app.services.chapter_quiz_service import start_quiz
from app.services.material_distillation_service import (
    CHAPTER_SYSTEM_PROMPT,
    ChapterDistillationOutput,
    DistilledConcept,
    DistilledConceptSchema,
    _sanitize_chapter_raw,
    content_hash,
    format_chapter_distillation_for_prompt,
    verify_chapter_distillation,
)
from app.services.prompt_assembler import (
    TOOL_POLICY_MODULES,
    PromptAssembler,
    _FORBIDDEN_INTERNAL_IDENTIFIERS,
    verify_assembled_prompt,
)
from app.services.question_variant_service import generate_jit_counterfactual_variant
from app.services.targeted_practice_service import plan_targeted_practice
from app.services.teaching_policy_service import (
    SPIRAL_PASS_STAGES,
    build_scoped_teaching_policy,
    resolve_spiral_pass_stage,
)
from app.utils.utc import utc_now_db


class _RecordingProvider:
    def __init__(self, responses: list[dict | str]):
        self.model = "test-spiral-model"
        self.responses = [
            r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
            for r in responses
        ]
        self.calls: list[dict] = []
        self.aclose = AsyncMock()

    async def chat(self, messages, system_prompt=None, **kwargs):
        self.calls.append({"messages": messages, "system_prompt": system_prompt, "kwargs": kwargs})
        return self.responses[len(self.calls) - 1]


def test_distillation_backward_compatibility_and_motivation_intuition_formatting():
    assert DistilledConcept is DistilledConceptSchema
    assert "problem_motivation" in CHAPTER_SYSTEM_PROMPT
    assert "core_intuition" in CHAPTER_SYSTEM_PROMPT
    assert "名人八卦" in CHAPTER_SYSTEM_PROMPT
    assert "照抄教材定义" in CHAPTER_SYSTEM_PROMPT

    source_text = (
        "第三章 中值定理。罗尔定理：若函数 f(x) 在闭区间 [a, b] 上连续、在开区间 (a, b) 内可导，"
        "且 f(a) = f(b)，则在 (a, b) 内至少存在一点 ξ 使得 f'(ξ) = 0。"
    )
    source_hash_val = content_hash(source_text)

    # Legacy cached JSON payload without problem_motivation / core_intuition must validate cleanly.
    legacy_raw = {
        "summary_index": "中值定理骨架",
        "concepts": [
            {
                "title": "罗尔定理",
                "quote": "若函数 f(x) 在闭区间 [a, b] 上连续、在开区间 (a, b) 内可导，且 f(a) = f(b)，则在 (a, b) 内至少存在一点 ξ 使得 f'(ξ) = 0。",
                "requires": ["闭区间连续", "开区间可导", "端点值相等"],
                "supports": "开区间内至少存在一个驻点",
                "does_not_establish": ["不能推出驻点唯一"],
                "counterexample": {"text": "f(x)=sin(x) 在 [0, 2π] 上有两个驻点", "origin": "model_derived"},
                "probe": "满足罗尔定理全部条件能否说明驻点只有一个？",
                "rubric": "能区分存在性与唯一性",
            }
        ],
    }
    legacy_sanitized = _sanitize_chapter_raw(legacy_raw)
    legacy_model = ChapterDistillationOutput.model_validate(legacy_sanitized)
    assert legacy_model.concepts[0].problem_motivation == ""
    assert legacy_model.concepts[0].core_intuition == ""

    legacy_payload, legacy_status = verify_chapter_distillation(
        source_text, legacy_raw, chapter_id=1, source_hash_val=source_hash_val
    )
    assert legacy_status == "auto_verified"
    legacy_formatted = format_chapter_distillation_for_prompt(legacy_payload)
    assert "罗尔定理" in legacy_formatted
    assert "问题起源[" not in legacy_formatted
    assert "核心直觉[" not in legacy_formatted

    # Upgraded payload with problem_motivation & core_intuition sanitizes and formats cleanly.
    rich_raw = {
        "summary_index": "中值定理核心骨架",
        "concepts": [
            {
                **legacy_raw["concepts"][0],
                "problem_motivation": "直接求函数零点或驻点往往无解析解，需要不解方程就判断极值转折点存在性的桥梁。",
                "core_intuition": "一条光滑曲线从同一高度出发又回到同一高度，中间必有至少一瞬间走平。",
            }
        ],
    }
    rich_payload, rich_status = verify_chapter_distillation(
        source_text, rich_raw, chapter_id=1, source_hash_val=source_hash_val
    )
    assert rich_status == "auto_verified"
    assert rich_payload["concepts"][0]["problem_motivation"].startswith("直接求函数零点")
    assert rich_payload["concepts"][0]["core_intuition"].startswith("一条光滑曲线")

    normal_text = format_chapter_distillation_for_prompt(rich_payload, independent=False)
    assert "问题起源[直接求函数零点或驻点往往无解析解" in normal_text
    assert "核心直觉[一条光滑曲线从同一高度出发又回到同一高度" in normal_text

    # Anti-spoiler independent mode must omit motivation, intuition, counterexample, and probe.
    indep_text = format_chapter_distillation_for_prompt(rich_payload, independent=True)
    assert "问题起源[" not in indep_text
    assert "核心直觉[" not in indep_text
    assert "反例(" not in indep_text
    assert "辨析追问" not in indep_text
    assert "不可推出[不能推出驻点唯一]" in indep_text
    assert "掌握判定要点" in indep_text


def test_resolve_spiral_pass_stage_progression_fast_track_and_overrides():
    # Natural progression by completed passes
    p1 = resolve_spiral_pass_stage(0)
    assert p1["stage"] == "overview"
    assert p1["pass_index"] == 1
    assert p1["overridden"] is False
    assert p1["cognitive_load"] == "low"

    p2 = resolve_spiral_pass_stage(1)
    assert p2["stage"] == "core_connect"
    assert p2["pass_index"] == 2
    assert p2["overridden"] is False
    assert p2["cognitive_load"] == "moderate"

    p3 = resolve_spiral_pass_stage(2)
    assert p3["stage"] == "boundary_flip"
    assert p3["pass_index"] == 3
    assert p3["overridden"] is False
    assert p3["cognitive_load"] == "high"

    p5 = resolve_spiral_pass_stage(4)
    assert p5["stage"] == "boundary_flip"
    assert p5["pass_index"] == 5

    # Mastery-based fast-tracking
    assert resolve_spiral_pass_stage(0, mastery_score=0.25)["stage"] == "overview"
    assert resolve_spiral_pass_stage(0, mastery_score=0.55)["stage"] == "core_connect"
    assert resolve_spiral_pass_stage(0, mastery_score=0.70)["stage"] == "core_connect"
    assert resolve_spiral_pass_stage(0, mastery_score=0.75)["stage"] == "boundary_flip"
    assert resolve_spiral_pass_stage(0, mastery_score=85.0)["stage"] == "boundary_flip"
    assert resolve_spiral_pass_stage(1, mastery_score=0.80)["stage"] == "boundary_flip"

    # Explicit user overrides ALWAYS win immediately
    ov_simple = resolve_spiral_pass_stage(4, mastery_score=0.95, requested_depth="simple")
    assert ov_simple["stage"] == "overview"
    assert ov_simple["overridden"] is True

    ov_zh_simple = resolve_spiral_pass_stage(3, requested_depth="先讲浅一点概览")
    assert ov_zh_simple["stage"] == "overview"
    assert ov_zh_simple["overridden"] is True

    ov_deep = resolve_spiral_pass_stage(0, mastery_score=0.1, requested_depth="deep")
    assert ov_deep["stage"] == "boundary_flip"
    assert ov_deep["overridden"] is True

    ov_hard = resolve_spiral_pass_stage(0, requested_depth="hard")
    assert ov_hard["stage"] == "boundary_flip"
    assert ov_hard["overridden"] is True

    ov_connect = resolve_spiral_pass_stage(0, requested_depth="core_connect")
    assert ov_connect["stage"] == "core_connect"
    assert ov_connect["overridden"] is True

    # Learner-facing guidance must NEVER leak internal identifiers or raw stage enum names
    for st in SPIRAL_PASS_STAGES:
        info = resolve_spiral_pass_stage(requested_depth=st)
        combined = f"{info['label']} {info['guidance']} {info['quiz_guidance']}".casefold()
        for ident in (*_FORBIDDEN_INTERNAL_IDENTIFIERS, *SPIRAL_PASS_STAGES, "spiral_stage"):
            assert ident not in combined


def test_scoped_teaching_policy_and_prompt_assembler_invariants():
    policy = build_scoped_teaching_policy(
        "worked_example",
        allow_questions=1,
        enabled_tools=("present_question_set",),
        include_full_baseline=True,
        spiral_stage="overview",
    )
    assert "问题起源" in policy
    assert "核心直觉" in policy
    assert "先把书读厚、再把书读薄" in policy
    assert "绝不照念教材段落" in policy
    assert "名人八卦" in policy
    assert "强行尬聊玩梗" in policy
    assert "初学第一遍先搭主线" in policy
    assert "三观送分题" in policy
    assert "近邻情形" in policy
    assert "纯抠字眼文字游戏" in policy

    lowered = policy.casefold()
    for ident in _FORBIDDEN_INTERNAL_IDENTIFIERS:
        assert ident not in lowered
    for stage_enum in SPIRAL_PASS_STAGES:
        assert stage_enum not in lowered

    # Restricted moves remain strictly clean and free of question_set / baseline bloat
    for restricted in ("answer_directly", "pause", "independent_check"):
        restricted_policy = build_scoped_teaching_policy(
            restricted,
            allow_questions=1,
            enabled_tools=("present_question_set",),
            include_full_baseline=True,
            spiral_stage="boundary_flip",
        )
        assert TOOL_POLICY_MODULES["question_set"] not in restricted_policy
        assert "先把书读厚" not in restricted_policy
        assert "当前学习轮次节奏" not in restricted_policy

    # PromptAssembler invariant verification passes with upgraded question_set policy
    assembler = PromptAssembler()
    assembled = assembler.assemble(
        teaching_move="active_recall",
        allow_questions=1,
        enabled_tools=("question_set",),
        decision_id="dec-spiral-qset",
    )
    check = verify_assembled_prompt(assembled, teaching_move="active_recall", allow_questions=1)
    assert check.ok, f"Invariant violations: {check.violations}"
    assert "三观送分题" in assembled.system_prompt
    assert "近邻情形" in assembled.system_prompt


@pytest.mark.asyncio
async def test_chapter_quiz_ai_adapts_by_spiral_stage_and_enforces_anti_giveaway():
    quiz_reply = {
        "questions": [
            {"index": 0, "question": "Q1", "reference_answer": "A1", "concept_id": None},
            {"index": 1, "question": "Q2", "reference_answer": "A2", "concept_id": None},
            {"index": 2, "question": "Q3", "reference_answer": "A3", "concept_id": None},
        ]
    }
    base_source = {
        "chapter_id": 7,
        "chapter_title": "事务隔离级别",
        "content": "可重复读隔离级别在 MVCC 下通过一致性读视图避免不可重复读，但当前读仍需间隙锁防范幻读。",
        "concepts": [],
        "followup": {},
    }

    prompts_by_stage: dict[str, str] = {}
    for stage in SPIRAL_PASS_STAGES:
        provider = _RecordingProvider([quiz_reply])
        await generate_quiz(provider, {**base_source, "spiral_stage": stage, "completed_passes": 1}, "Use Chinese.")
        prompt = provider.calls[0]["messages"][0]["content"]
        prompts_by_stage[stage] = prompt
        # Anti-giveaway & anti-wordplay rules always active
        assert "Anti-giveaway & discrimination rule" in prompt
        assert "三观" in prompt
        assert "pure wordplay" in prompt
        # Raw spiral metadata must not be dumped inside untrusted chapter_source JSON
        assert '"spiral_stage"' not in prompt
        assert '"completed_passes"' not in prompt

    assert "First-Pass Overview & Core Intuition" in prompts_by_stage["overview"]
    assert "Avoid intimidating multi-condition nested traps" in prompts_by_stage["overview"]
    assert "Connecting Core Mechanisms" in prompts_by_stage["core_connect"]
    assert "method/rule A vs B" in prompts_by_stage["core_connect"]
    assert "Single-Condition Boundary Flip & Near-Miss Traps" in prompts_by_stage["boundary_flip"]
    assert "minimal counterfactuals" in prompts_by_stage["boundary_flip"]


@pytest.mark.asyncio
async def test_chapter_quiz_service_wires_completed_passes_into_spiral_stage(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'spiral_quiz.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    quiz_reply = {
        "questions": [
            {"index": 0, "question": "为什么需要 MVCC？", "reference_answer": "读写不互相阻塞", "concept_id": None},
            {"index": 1, "question": "快照读看到哪个版本？", "reference_answer": "ReadView 可见版本", "concept_id": None},
            {"index": 2, "question": "当前读为何仍要加锁？", "reference_answer": "防止写冲突与幻读", "concept_id": None},
        ]
    }
    try:
        async with factory.begin() as db:
            user = User(username="spiral_u", email="spiral@test.local", hashed_password="h")
            db.add(user)
            await db.flush()
            uid = int(user.id)
            mat = Material(user_id=uid, title="数据库内核")
            db.add(mat)
            await db.flush()
            ch = Chapter(
                material_id=mat.id,
                title="MVCC 与锁",
                order_index=1,
                content="MVCC 通过版本链和 ReadView 实现无锁快照读，而写操作和当前读依赖行锁与间隙锁保证一致性。" * 3,
                content_status="ready",
            )
            db.add(ch)
            await db.flush()
            cid = int(ch.id)

        # Pass 1: 0 completed attempts -> overview
        prov1 = _RecordingProvider([quiz_reply])
        with patch("app.services.chapter_quiz_service.AIProviderFactory.create_provider", AsyncMock(return_value=prov1)):
            async with factory() as db:
                res1 = await start_quiz(db, uid, cid, str(uuid4()))
        async with factory() as db:
            row1 = await db.get(ChapterQuizAttempt, res1["id"])
            assert row1.source_json["completed_passes"] == 0
            assert row1.source_json["spiral_stage"] == "overview"
            assert "First-Pass Overview" in prov1.calls[0]["messages"][0]["content"]
            # Mark Pass 1 completed
            row1.status = "completed"
            row1.submitted_at = utc_now_db()
            await db.commit()

        # Pass 2: 1 completed attempt -> core_connect
        prov2 = _RecordingProvider([quiz_reply])
        with patch("app.services.chapter_quiz_service.AIProviderFactory.create_provider", AsyncMock(return_value=prov2)):
            async with factory() as db:
                res2 = await start_quiz(db, uid, cid, str(uuid4()))
        async with factory() as db:
            row2 = await db.get(ChapterQuizAttempt, res2["id"])
            assert row2.source_json["completed_passes"] == 1
            assert row2.source_json["spiral_stage"] == "core_connect"
            assert "Connecting Core Mechanisms" in prov2.calls[0]["messages"][0]["content"]
            # Mark Pass 2 completed
            row2.status = "completed"
            row2.submitted_at = utc_now_db()
            await db.commit()

        # Pass 3: 2 completed attempts -> boundary_flip
        prov3 = _RecordingProvider([quiz_reply])
        with patch("app.services.chapter_quiz_service.AIProviderFactory.create_provider", AsyncMock(return_value=prov3)):
            async with factory() as db:
                res3 = await start_quiz(db, uid, cid, str(uuid4()))
        async with factory() as db:
            row3 = await db.get(ChapterQuizAttempt, res3["id"])
            assert row3.source_json["completed_passes"] == 2
            assert row3.source_json["spiral_stage"] == "boundary_flip"
            assert "Single-Condition Boundary Flip" in prov3.calls[0]["messages"][0]["content"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_question_variant_single_choice_near_miss_rules_and_blind_verify():
    source_dict = {
        "id": 101,
        "item_no": "1",
        "stem": "袋中有3个红球和2个蓝球，不放回抽两次，已知第一次为红，求第二次为红的概率。",
        "official_answer": "1/2",
        "usability_level": "verifiable",
    }
    step1_choice_reply = {
        "shared_context": "",
        "stem": "袋中有3个红球和2个蓝球，改为有放回地抽两次，已知第一次抽到红球，第二次抽到红球的概率是多少？",
        "format": "choice",
        "options": [
            "A. 3/5（有放回使两次抽取独立，袋中红球占比不变）",
            "B. 1/2（若改为不放回且已知首球为红时的条件概率）",
            "C. 2/5（若改为求第二次抽到蓝球时的概率）",
            "D. 9/25（若改为求两次都抽到红球的联合概率）",
        ],
        "kept_conditions": ["袋中有3红2蓝", "已知第一次抽到红球"],
        "changed_conditions": ["由不放回改为有放回抽取"],
        "expected_shift": "条件概率由 2/4=1/2 变为独立事件概率 3/5",
        "proposed_answer": "A",
        "rubric": "判断抽取是否独立并计算第二次抽红概率",
        "answer_explanation": "有放回时袋中球数不变，第二次抽红概率为 3/5。",
        "acceptable_alternatives": ["3/5"],
    }
    step2_blind_reply = {
        "independent_answer": "A",
        "reasoning": "有放回抽取相互独立，第二次抽到红球的概率仍为 3/5，对应选项 A。",
        "issues": [],
    }
    provider = _RecordingProvider([step1_choice_reply, step2_blind_reply])
    variant = await generate_jit_counterfactual_variant(
        provider,
        source=source_dict,
        goal="minimal_counterfactual",
        format_hint="single_choice",
        spiral_stage="overview",
    )

    assert variant["requested_format"] == "choice"
    assert variant["format"] == "choice"
    assert variant["verified"] is True
    assert variant["usability_level"] == "practice"
    assert variant["grants_formal_mastery"] is False

    step1_prompt = provider.calls[0]["messages"][0]["content"]
    assert "STRICT NEAR-MISS MECHANISM DISTRACTOR RULE" in step1_prompt
    assert "当前前提下错误，但只需改动一个实质条件/前提就会成立" in step1_prompt
    assert "三观送分" in step1_prompt
    assert "严禁纯抠字眼文字游戏" in step1_prompt
    assert "Spiral Pass Calibration (First-Pass Overview)" in step1_prompt

    # Step 2 blind verification must NEVER see proposed_answer or official_answer
    step2_prompt = provider.calls[1]["messages"][0]["content"]
    assert "proposed_answer" not in step2_prompt
    assert "official_answer" not in step2_prompt

    # Default spiral_stage=None omits spiral calibration text (preserves existing behavior)
    default_provider = _RecordingProvider([step1_choice_reply, step2_blind_reply])
    await generate_jit_counterfactual_variant(
        default_provider,
        source=source_dict,
        goal="minimal_counterfactual",
        format_hint="short_answer",
    )
    default_prompt = default_provider.calls[0]["messages"][0]["content"]
    assert "Spiral Pass Calibration" not in default_prompt


@pytest.mark.asyncio
async def test_targeted_practice_forwards_format_hint_and_spiral_stage(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'tp_spiral.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    try:
        async with factory.begin() as db:
            user = User(username="tp_u", email="tp@test.local", hashed_password="h")
            db.add(user)
            await db.flush()
            uid = int(user.id)
            mat = Material(user_id=uid, title="概率论")
            db.add(mat)
            await db.flush()
            src = QuestionSource(
                user_id=uid,
                source_kind="textbook",
                source_id=mat.id,
                source_revision="rev1",
                locator="q:1",
                part_path="",
                item_no="1",
                item_revision="ir1",
                stem="袋中3红2蓝不放回抽两次，已知第一次为红，求第二次为红的概率。",
                official_answer="1/2",
                answer_origin="official_key",
                usability_level="verifiable",
            )
            db.add(src)
            await db.flush()
            mat_id = int(mat.id)

        fake_variant = {
            "variant_id": "var_test123",
            "parent_source_id": 1,
            "goal": "minimal_counterfactual",
            "format": "choice",
            "requested_format": "choice",
            "shared_context": "",
            "stem": "变式题干",
            "options": ["A. 3/5", "B. 1/2", "C. 2/5", "D. 9/25"],
            "kept_conditions": ["3红2蓝"],
            "changed_conditions": ["有放回"],
            "expected_shift": "独立事件",
            "proposed_answer": "A",
            "independent_answer": "A",
            "rubric": "判断独立性",
            "answer_explanation": "3/5",
            "verified": True,
            "verification_note": "verified",
            "verification_issues": [],
            "usability_level": "practice",
            "grants_formal_mastery": False,
            "is_ai_variant": True,
        }
        mock_gen = AsyncMock(return_value=fake_variant)
        with patch("app.services.targeted_practice_service.generate_jit_counterfactual_variant", mock_gen):
            async with factory() as db:
                plan = await plan_targeted_practice(
                    db,
                    uid,
                    material_id=mat_id,
                    count=1,
                    mode="practice",
                    generate_counterfactual=True,
                    format_hint="single_choice",
                    spiral_stage="core_connect",
                    provider_override=SimpleNamespace(model="stub", aclose=AsyncMock()),
                )
        assert plan["generated_variant_count"] == 1
        assert mock_gen.await_count == 1
        call_kwargs = mock_gen.await_args.kwargs
        assert call_kwargs["format_hint"] == "single_choice"
        assert call_kwargs["spiral_stage"] == "core_connect"
    finally:
        await engine.dispose()


def test_adaptive_card_count_and_no_rigid_5_card_or_2400_char_truncation():
    """Dense chapters with 9 distinct mechanisms must NOT be truncated at 5 cards or 2,400 chars."""
    from app.services.folder_distillation_service import FOLDER_SYSTEM_PROMPT
    from app.services.material_distillation_service import (
        BOOK_SYSTEM_PROMPT,
        BookDistillationOutput,
        CHAPTER_SYSTEM_PROMPT,
        ChapterDistillationOutput,
        _sanitize_book_raw,
        _sanitize_chapter_raw,
        _synthesis_json_char_budget,
        serialize_bounded_json_items,
    )

    # 1. Prompts use adaptive density guidance rather than rigid 2~5 / 4~8 ceilings.
    assert "2~5 条" not in CHAPTER_SYSTEM_PROMPT
    assert "4~8 个" not in BOOK_SYSTEM_PROMPT
    assert "4~8 个" not in FOLDER_SYSTEM_PROMPT
    assert "不设死板条数" in CHAPTER_SYSTEM_PROMPT
    assert "既不为凑数硬拆" in CHAPTER_SYSTEM_PROMPT

    # 2. 9 dense concept cards survive _sanitize_chapter_raw -> schema -> format_chapter_distillation_for_prompt.
    raw_concepts = [
        {
            "title": f"核心机制#{i}：高速缓存一致性与局部性控制",
            "quote": f"第{i}条原文逐字引用：当满足条件{i}时，系统在吞吐与延迟之间达到最优平衡点。",
            "problem_motivation": f"背景动机{i}：解决多核访存场景下第{i}类带宽与一致性冲突，避免总线上出现无效广播风暴。",
            "core_intuition": f"一句话直觉{i}：把第{i}类高频访问数据留在离计算单元最近的层级并标记独占状态。",
            "requires": [f"前置条件A{i}", f"前置条件B{i}"],
            "supports": f"在满足上述前提时，可以稳定获得第{i}项性能或正确性保证。",
            "does_not_establish": [f"不可误推：条件{i}不满足时仍能自动保证强一致性"],
            "counterexample": {
                "text": f"反例{i}：当两个核心反复写入同一缓存行的不同字节时，第{i}项优化会触发伪共享抖动。",
                "origin": "model_derived",
            },
            "probe": f"探测题{i}：如果撤掉前置条件A{i}，系统行为会发生什么具体退化？",
            "rubric": f"判定要点{i}：能准确指出前置条件A{i}失效后引发的因果链条与后果。",
        }
        for i in range(1, 10)
    ]
    sanitized = _sanitize_chapter_raw({"summary_index": "本章覆盖9个独立核心机制。", "concepts": raw_concepts})
    validated = ChapterDistillationOutput.model_validate(sanitized)
    assert len(validated.concepts) == 9

    formatted_full = format_chapter_distillation_for_prompt(validated.model_dump())
    assert len(formatted_full) > 2400
    for i in range(1, 10):
        assert f"核心机制#{i}：" in formatted_full
    assert "判定要点9" not in formatted_full  # non-independent mode omits rubric
    assert "反例9：" in formatted_full  # card #9 rendered completely without mid-card cut

    # 3. Explicit max_chars trims strictly on whole-card boundaries and indexes omitted titles.
    formatted_bounded = format_chapter_distillation_for_prompt(validated.model_dump(), max_chars=1400)
    assert len(formatted_bounded) <= 1400
    assert "其余已核验核心卡片（可按需读取完整版）：" in formatted_bounded
    assert "核心机制#9：" in formatted_bounded
    # Every rendered card line must end cleanly (never cut mid-field)
    for ln in formatted_bounded.splitlines():
        if ln and ln[0].isdigit() and ". 核心机制#" in ln:
            assert "| 辨析追问: 探测题" in ln and ln.endswith("具体退化？")

    # 4. Book distillation schema/sanitizer supports 10+ mental models and 15+ concept_chain links.
    # 4. Book distillation schema/sanitizer has ZERO arbitrary 16/24/12 ceilings (22 models, 35 chains, 18 limits).
    raw_book = {
        "summary_index": "全书覆盖22个跨章心智模型。",
        "mental_models": [
            {
                "name": f"全书模型#{i}",
                "mechanism": f"解释第{i}条跨章因果机制。",
                "when_to_use": f"适用场景{i}",
                "pitfalls": [f"陷阱{i}"],
            }
            for i in range(1, 23)
        ],
        "concept_chain": [f"第{i}章 -> 第{i + 1}章" for i in range(1, 36)],
        "honest_limits": [f"边界{i}" for i in range(1, 19)],
    }
    validated_book = BookDistillationOutput.model_validate(_sanitize_book_raw(raw_book))
    assert len(validated_book.mental_models) == 22
    assert len(validated_book.concept_chain) == 35
    assert len(validated_book.honest_limits) == 18

    # 22 chapter concepts also survive without any 16-card cap.
    raw_22_concepts = [
        {
            "title": f"独立机制#{i}",
            "quote": f"第{i}条原文逐字引用：满足条件{i}时系统保持稳定。",
            "supports": f"支持第{i}条结论。",
            "requires": [f"前提{j}" for j in range(1, 13)],
            "does_not_establish": [f"误推{j}" for j in range(1, 13)],
        }
        for i in range(1, 23)
    ]
    validated_22 = ChapterDistillationOutput.model_validate(
        _sanitize_chapter_raw({"summary_index": "超厚重章节。", "concepts": raw_22_concepts})
    )
    assert len(validated_22.concepts) == 22
    assert len(validated_22.concepts[0].requires) == 12
    assert len(validated_22.concepts[0].does_not_establish) == 12

    # 5. partition_json_items_lossless covers 100% of items across complete-item JSON batches (zero dropped).
    from app.services.material_distillation_service import partition_json_items_lossless

    many_chapters = [
        {"chapter_id": i, "title": f"第{i}讲", "summary": "核心摘要" * 60, "concepts": [f"概念{i}-{j}" for j in range(6)]}
        for i in range(1, 81)
    ]
    batches = partition_json_items_lossless({"book_title": "大部头80讲"}, "chapters", many_chapters, max_chars=5000)
    assert len(batches) > 3
    seen_ids = [item["chapter_id"] for batch in batches for item in batch]
    assert seen_ids == list(range(1, 81))
    for batch in batches:
        encoded = json.dumps({"book_title": "大部头80讲", "chapters": batch}, ensure_ascii=False)
        assert len(encoded) <= 5000 or len(batch) == 1
        assert json.loads(encoded)["chapters"] == batch

    # 6. Dynamic budget scales cleanly with provider context_window without an artificial 120k cap.
    small_budget = _synthesis_json_char_budget(SimpleNamespace(context_window=8192, max_output_tokens=2048))
    large_budget = _synthesis_json_char_budget(SimpleNamespace(context_window=128000, max_output_tokens=8192))
    huge_budget = _synthesis_json_char_budget(SimpleNamespace(context_window=1_000_000, max_output_tokens=65536))
    assert 8000 <= small_budget < large_budget < huge_budget


@pytest.mark.asyncio
async def test_lossless_mapreduce_synthesis_and_full_native_output_budget():
    """Oversized books/folders use lossless Map-Reduce (0 items dropped) and full native provider output."""
    from app.services.material_distillation_service import (
        BOOK_SYSTEM_PROMPT,
        synthesize_items_lossless,
    )
    from app.services.silent_ai_policy import call_silent_chat, silent_output_budget

    # 1. Full native provider output budget: never shrinks a 32k/65k cloud model to 3200/4096.
    big_cloud = SimpleNamespace(
        model="gpt-5",
        provider_name="openai",
        base_url="https://api.openai.com/v1",
        max_output_tokens=32768,
        context_window=128000,
    )
    eff_full, _ = silent_output_budget(big_cloud, 1800, use_full_provider_output=True)
    assert eff_full == 32768

    observed_max_tokens: list[int] = []

    async def fake_big_chat(messages, *, system_prompt=None, temperature=None, max_tokens=None, reasoning_effort=None):
        observed_max_tokens.append(int(max_tokens))
        return '{"ok": true}'

    big_cloud.chat = fake_big_chat
    await call_silent_chat(
        big_cloud,
        [{"role": "user", "content": "短章节内容"}],
        system_prompt="sys",
        use_full_provider_output=True,
    )
    assert observed_max_tokens[-1] == 32768

    # 2. Small context window physically clamps output ONLY to avoid HTTP 400 (never below 1024).
    tiny_ctx = SimpleNamespace(
        model="local-8k",
        provider_name="ollama",
        base_url="http://localhost:11434/v1",
        max_output_tokens=16384,
        context_window=8192,
    )
    tiny_observed: list[int] = []

    async def fake_tiny_chat(messages, *, system_prompt=None, temperature=None, max_tokens=None, reasoning_effort=None):
        tiny_observed.append(int(max_tokens))
        return '{"ok": true}'

    tiny_ctx.chat = fake_tiny_chat
    await call_silent_chat(
        tiny_ctx,
        [{"role": "user", "content": "x " * 4000}],
        system_prompt="sys",
        use_full_provider_output=True,
    )
    assert 1024 <= tiny_observed[-1] < 8192

    # 3. Lossless Map-Reduce synthesis: 25 items forced into multiple batches -> EVERY item 1..25 reaches LLM + 1 Reduce call.
    seen_item_ids: list[int] = []
    reduce_seen: list[int] = []

    async def mapreduce_chat(messages, *, system_prompt=None, temperature=None, max_tokens=None, reasoning_effort=None):
        payload = json.loads(messages[0]["content"])
        if payload.get("merge_stage"):
            reduce_seen.append(len(payload["partial_skeletons"]))
            merged_models = [
                {"name": f"统一心智模型#{i}", "mechanism": f"贯穿全部批次的规律{i}", "when_to_use": "全局适用", "pitfalls": []}
                for i in range(1, 4)
            ]
            return json.dumps({
                "summary_index": "全量25篇资料无损归并骨架。",
                "mental_models": merged_models,
                "concept_chain": ["批次1主线 -> 批次N主线"],
                "honest_limits": ["所有细节以原资料为准"],
            }, ensure_ascii=False)
        batch_ids = [item["material_id"] for item in payload["materials"]]
        seen_item_ids.extend(batch_ids)
        b_idx = payload.get("batch_index", 1)
        return json.dumps({
            "summary_index": f"批次{b_idx}覆盖{batch_ids[0]}-{batch_ids[-1]}",
            "mental_models": [
                {"name": f"批次{b_idx}模型", "mechanism": f"归纳资料{batch_ids[0]}到{batch_ids[-1]}", "when_to_use": "本批主题", "pitfalls": []}
            ],
            "concept_chain": [f"资料{batch_ids[0]} -> 资料{batch_ids[-1]}"],
            "honest_limits": [],
        }, ensure_ascii=False)

    mr_provider = SimpleNamespace(
        model="gpt-5",
        provider_name="openai",
        max_output_tokens=32768,
        context_window=128000,
        chat=mapreduce_chat,
    )
    folder_items = [
        {"material_id": i, "title": f"论文#{i}", "summary": "核心摘要内容" * 35, "key_points": [f"要点{i}-a", f"要点{i}-b"]}
        for i in range(1, 26)
    ]
    result, total_calls = await synthesize_items_lossless(
        mr_provider,
        envelope={"folder_path": "AI Agent 论文合集"},
        list_key="materials",
        items=folder_items,
        system_prompt=BOOK_SYSTEM_PROMPT,
        timeout=30.0,
        reasoning_budget=4800,
        max_chars_override=2600,
    )
    assert seen_item_ids == list(range(1, 26))  # ZERO items dropped!
    assert len(reduce_seen) == 1 and reduce_seen[0] > 1
    assert total_calls == reduce_seen[0] + 1
    assert result["summary_index"] == "全量25篇资料无损归并骨架。"
    assert len(result["mental_models"]) == 3
