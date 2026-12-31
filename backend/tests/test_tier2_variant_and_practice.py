"""Tests for JIT counterfactual variants, targeted practice planning, quiz exercise selection, and API routes."""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.routers.question_distillation import router as distillation_router
from app.services.chapter_quiz_service import _select_representative_exercises
from app.services.question_variant_service import (
    _answers_equivalent,
    _parse_options,
    cache_variant_on_analysis,
    generate_jit_counterfactual_variant,
    get_cached_variants_for_source,
)
from app.services.targeted_practice_service import (
    match_anchor_for_misconception,
    plan_targeted_practice,
    semantic_select_from_tier1,
)
from app.services.textbook_exercises import Exercise


def _make_provider(responses: list[dict | str]) -> SimpleNamespace:
    serialized = [
        r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)
        for r in responses
    ]
    return SimpleNamespace(
        model="test-model",
        aclose=AsyncMock(),
        chat=AsyncMock(side_effect=serialized),
    )


class QuestionVariantServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "variant.db")
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            user = User(
                username="var-owner",
                email="var-owner@example.test",
                hashed_password="hash",
            )
            db.add(user)
            await db.flush()
            self.uid = int(user.id)
            mat = Material(user_id=self.uid, title="Probability & CS")
            db.add(mat)
            await db.flush()
            self.material_id = int(mat.id)
            src = QuestionSource(
                user_id=self.uid,
                source_kind="textbook",
                source_id=self.material_id,
                source_revision="srev-1",
                locator="item:1",
                part_path="",
                item_no="1",
                item_revision="irev-1",
                stem="袋中有3个红球和2个蓝球，不放回抽两次，已知第一次为红，求第二次为红的概率？",
                official_answer="1/2",
                answer_origin="official_key",
                usability_level="verifiable",
            )
            db.add(src)
            await db.flush()
            self.source_id = int(src.id)
            t2 = QuestionAnalysis(
                user_id=self.uid,
                question_source_id=self.source_id,
                item_revision="irev-1",
                tier="tier2_deep",
                analyzer_version="v1",
                status="ready",
                usability_level="verifiable",
                payload_json={"direct_target": "条件概率计算"},
            )
            db.add(t2)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_math_probability_minimal_counterfactual_blind_verify_and_guardrail(self):
        provider = _make_provider([
            {
                "stem": "袋中有3个红球和2个蓝球，不放回依次抽两次，若第一次不看颜色，求第二次抽到红球的概率并说明理由。",
                "format": "short_answer",
                "options": [],
                "kept_conditions": ["3个红球和2个蓝球", "不放回依次抽两次", "求第二次抽到红球的概率"],
                "changed_conditions": ["将“已知第一次为红”改为“第一次不看颜色”"],
                "expected_shift": "概率由条件概率 1/2 变为无条件边际概率 3/5，需用全概率或对称性解释",
                "proposed_answer": "3/5",
                "rubric": "需说明按第一次颜色全概率加权或抽签对称性，不能只写数值",
                "answer_explanation": "P(第2次红)=3/5*2/4 + 2/5*3/4 = 3/5",
                "acceptable_alternatives": ["0.6"],
            },
            {
                "independent_answer": "0.6",
                "reasoning": "由对称性或全概率公式，3/5*2/4 + 2/5*3/4 = 3/5 = 0.6",
                "conditions_sufficient": True,
                "unique_option": None,
                "matching_options": [],
                "issues": [],
            },
        ])
        source = {
            "id": self.source_id,
            "item_revision": "irev-1",
            "stem": "袋中有3个红球和2个蓝球，不放回抽两次，已知第一次为红，求第二次为红的概率？",
            "official_answer": "1/2",
        }
        variant = await generate_jit_counterfactual_variant(
            provider,
            source=source,
            chapter_knowledge="全概率公式与条件概率边界",
            learner_wrong_answer="不放回所以第二次概率一定小于3/5",
            goal="minimal_counterfactual",
        )
        self.assertTrue(variant["verified"])
        self.assertEqual(variant["verification_note"], "verified")
        self.assertEqual(variant["usability_level"], "practice")
        self.assertFalse(variant["grants_formal_mastery"])
        self.assertTrue(variant["is_ai_variant"])
        self.assertEqual(variant["format"], "short_answer")
        self.assertEqual(provider.chat.await_count, 2)

        # Verify blind Step 2 prompt never leaks proposed_answer or parent official_answer
        second_call_messages = provider.chat.call_args_list[1].args[0]
        verify_prompt = second_call_messages[0]["content"]
        self.assertNotIn("proposed_answer", verify_prompt)
        self.assertNotIn("3/5", verify_prompt)
        self.assertNotIn("1/2", verify_prompt)

    async def test_non_math_408_os_and_humanities_reading_counterfactuals(self):
        # 408 OS Deadlock question
        os_provider = _make_provider([
            {
                "stem": "系统中有两类互斥不可剥夺资源 R1、R2，若规定所有进程必须按编号从小到大顺序申请资源，系统是否仍可能发生死锁？请说明理由。",
                "format": "short_answer",
                "options": [],
                "kept_conditions": ["资源互斥使用", "不可剥夺", "进程持有并等待"],
                "changed_conditions": ["将自由申请顺序改为按资源编号递增有序申请"],
                "expected_shift": "结论由可能死锁变为不会发生死锁，因为破坏了循环等待条件",
                "proposed_answer": "不会发生死锁，因为按编号有序申请破坏了循环等待条件",
                "rubric": "需指出死锁四个必要条件中被破坏的是循环等待",
                "answer_explanation": "有序资源分配法破坏循环等待，从而预防死锁。",
            },
            {
                "independent_answer": "不会发生死锁，有序申请打破了循环等待必要条件",
                "reasoning": "按资源编号顺序申请不会形成进程-资源等待环路，破坏循环等待，因此不会死锁。",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        os_variant = await generate_jit_counterfactual_variant(
            os_provider,
            source={
                "stem": "两个进程分别以相反顺序申请互斥且不可剥夺资源 R1 与 R2，判断是否可能死锁。",
                "official_answer": "可能发生死锁，满足互斥、请求与保持、不可剥夺和循环等待四个必要条件",
            },
            goal="minimal_counterfactual",
        )
        self.assertTrue(os_variant["verified"])
        self.assertEqual(os_variant["usability_level"], "practice")
        self.assertFalse(os_variant["grants_formal_mastery"])

        # Humanities reading comprehension question
        reading_provider = _make_provider([
            {
                "shared_context": "某评论认为：城市慢行改造能提高沿街小店客流，前提是周边公共交通衔接顺畅。",
                "stem": "若文段中新增调查显示“改造路段周边公交站点均被撤除且缺乏替代接驳”，作者原有结论的成立程度会如何变化？请结合论证前提说明。",
                "format": "short_answer",
                "options": [],
                "kept_conditions": ["保留原评论对慢行改造与客流关系的论点", "保留公交衔接顺畅作为前提"],
                "changed_conditions": ["补充反事实证据：周边公交接驳被撤除"],
                "expected_shift": "由支持原结论转为削弱原结论，因为关键前提不成立",
                "proposed_answer": "原结论被削弱，因为其依赖的公共交通衔接顺畅前提不再成立",
                "rubric": "需指出新证据否定了论证依赖的必要前提从而削弱结论",
                "answer_explanation": "前提被否定后，原推论难以成立。",
            },
            {
                "independent_answer": "削弱了作者原有结论，因为公交接驳顺畅这一关键前提不再满足",
                "reasoning": "原结论建立在公交衔接顺畅的前提上，撤除站点直接否定该前提，故削弱结论。",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        reading_variant = await generate_jit_counterfactual_variant(
            reading_provider,
            source={
                "shared_context": "某评论认为：城市慢行改造能提高沿街小店客流，前提是周边公共交通衔接顺畅。",
                "stem": "作者认为慢行改造能够提升客流的关键前提是什么？",
                "official_answer": "周边公共交通衔接顺畅",
            },
            goal="minimal_counterfactual",
        )
        self.assertTrue(reading_variant["verified"])
        self.assertEqual(reading_variant["usability_level"], "practice")
        self.assertFalse(reading_variant["grants_formal_mastery"])

    async def test_rejects_multi_condition_change_as_minimal_counterfactual(self):
        provider = _make_provider([
            {
                "stem": "改为有放回抽样且同时改为第一次不看颜色，求第二次为红的概率。",
                "format": "short_answer",
                "kept_conditions": ["3红2蓝"],
                "changed_conditions": ["不放回改为放回", "已知第一次为红改为第一次不看颜色"],
                "expected_shift": "概率由 1/2 变为 3/5",
                "proposed_answer": "3/5",
                "rubric": "给出计算过程",
                "answer_explanation": "放回抽样每次独立，概率为 3/5。",
            },
            {
                "independent_answer": "3/5",
                "reasoning": "有放回抽样独立同分布，第二次红球概率为 3/5。",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        variant = await generate_jit_counterfactual_variant(
            provider,
            source={"stem": "3红2蓝不放回，已知第一次为红，求第二次为红的概率？", "official_answer": "1/2"},
            goal="minimal_counterfactual",
        )
        self.assertFalse(variant["verified"])
        self.assertIn("multi_condition_change", variant["verification_issues"])
        self.assertEqual(variant["usability_level"], "needs_check")

    async def test_rejects_parent_answer_copy_leak(self):
        provider = _make_provider([
            {
                "stem": "袋中有3红2蓝，不放回抽两次，第一次不看颜色，求第二次为红的概率？",
                "format": "short_answer",
                "kept_conditions": ["3红2蓝", "不放回"],
                "changed_conditions": ["已知第一次为红改为第一次不看颜色"],
                "expected_shift": "改变条件后答案发生变化，不再沿用条件概率",
                "proposed_answer": "2/4",  # Numerically equivalent to parent's 1/2!
                "rubric": "按全概率计算",
                "answer_explanation": "同上得 2/4",
            },
            {
                "independent_answer": "1/2",
                "reasoning": "错误复算仍得 1/2",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        variant = await generate_jit_counterfactual_variant(
            provider,
            source={"stem": "3红2蓝不放回，已知第一次为红，求第二次为红的概率？", "official_answer": "1/2"},
            goal="minimal_counterfactual",
        )
        self.assertFalse(variant["verified"])
        self.assertEqual(variant["verification_note"], "parent_answer_leak")
        self.assertIn("parent_answer_leak", variant["verification_issues"])
        self.assertEqual(variant["usability_level"], "needs_check")

    async def test_mcq_duplicate_equivalent_fraction_options_downgraded_and_flagged(self):
        provider = _make_provider([
            {
                "stem": "3红2蓝不放回，第一次不看颜色，第二次为红的概率是？",
                "format": "choice",
                "options": ["A. 1/2", "B. 2/4", "C. 3/5", "D. 1/3"],
                "kept_conditions": ["3红2蓝", "不放回"],
                "changed_conditions": ["第一次改为不看颜色"],
                "expected_shift": "答案由 1/2 变为 3/5",
                "proposed_answer": "C",
                "rubric": "利用全概率公式计算",
                "answer_explanation": "3/5*2/4 + 2/5*3/4 = 3/5",
            },
            {
                "independent_answer": "3/5",
                "reasoning": "由对称性得 3/5",
                "conditions_sufficient": True,
                "unique_option": "C",
                "matching_options": ["C"],
                "issues": [],
            },
        ])
        variant = await generate_jit_counterfactual_variant(
            provider,
            source={"stem": "3红2蓝不放回，已知第一次为红，求第二次为红的概率？", "official_answer": "1/2"},
            goal="minimal_counterfactual",
            format_hint="choice",
        )
        self.assertFalse(variant["verified"])
        self.assertTrue(variant["downgraded_from_choice"])
        self.assertEqual(variant["format"], "short_answer")
        self.assertEqual(variant["options"], [])
        self.assertIn("duplicate_options", variant["verification_issues"])
        self.assertEqual(variant["usability_level"], "needs_check")

    async def test_independent_resolve_mismatch_math_and_cs_polarity(self):
        # Math mismatch
        math_provider = _make_provider([
            {
                "stem": "3红2蓝不放回，第一次不看颜色，求第二次为红的概率？",
                "format": "short_answer",
                "kept_conditions": ["3红2蓝", "不放回"],
                "changed_conditions": ["已知第一次为红改为第一次不看颜色"],
                "expected_shift": "概率由 1/2 变为 2/5",
                "proposed_answer": "2/5",
                "rubric": "说明计算依据",
                "answer_explanation": "2/5",
            },
            {
                "independent_answer": "3/5",
                "reasoning": "全概率公式得到 3/5",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        math_var = await generate_jit_counterfactual_variant(
            math_provider,
            source={"stem": "3红2蓝不放回，已知第一次为红，求第二次为红的概率？", "official_answer": "1/2"},
        )
        self.assertFalse(math_var["verified"])
        self.assertEqual(math_var["verification_note"], "independent_solve_mismatch")
        self.assertEqual(math_var["usability_level"], "needs_check")

        # CS polarity conflict mismatch
        cs_provider = _make_provider([
            {
                "stem": "若所有进程按资源编号递增申请互斥不可剥夺资源，是否会发生死锁？",
                "format": "short_answer",
                "kept_conditions": ["互斥", "不可剥夺"],
                "changed_conditions": ["强制按编号顺序申请资源"],
                "expected_shift": "结论变化",
                "proposed_answer": "会发生死锁，因为仍满足互斥与不可剥夺",
                "rubric": "检查四个必要条件",
                "answer_explanation": "会发生死锁",
            },
            {
                "independent_answer": "不会发生死锁，因为破坏了循环等待条件",
                "reasoning": "按编号顺序申请不可能构成循环等待环路",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        cs_var = await generate_jit_counterfactual_variant(
            cs_provider,
            source={"stem": "两进程交叉申请 R1 和 R2 是否死锁？", "official_answer": "可能死锁"},
        )
        self.assertFalse(cs_var["verified"])
        self.assertEqual(cs_var["verification_note"], "independent_solve_mismatch")
        self.assertEqual(cs_var["usability_level"], "needs_check")

        # Humanities stance conflict mismatch
        hum_provider = _make_provider([
            {
                "stem": "若周边公交站点全部撤除，作者关于慢行改造提高客流的结论如何变化？",
                "format": "short_answer",
                "kept_conditions": ["保留原论证前提"],
                "changed_conditions": ["公交站点全部撤除"],
                "expected_shift": "结论方向变化",
                "proposed_answer": "原结论被加强，客流将进一步提升",
                "rubric": "结合前提判断削弱或加强",
                "answer_explanation": "加强",
            },
            {
                "independent_answer": "原结论被削弱，因为公交衔接前提不再成立",
                "reasoning": "前提失效，削弱原结论",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        hum_var = await generate_jit_counterfactual_variant(
            hum_provider,
            source={"stem": "作者认为慢行改造提升客流的前提是什么？", "official_answer": "公交顺畅"},
        )
        self.assertFalse(hum_var["verified"])
        self.assertEqual(hum_var["verification_note"], "independent_solve_mismatch")
        self.assertEqual(hum_var["usability_level"], "needs_check")

    async def test_cache_variant_caps_at_six_and_invalidates_on_revision_change(self):
        async with self.factory.begin() as db:
            # Unverified variant is never cached
            unverified_ok = await cache_variant_on_analysis(
                db,
                self.uid,
                self.source_id,
                {"variant_id": "bad", "verified": False, "usability_level": "needs_check", "stem": "bad"},
            )
            self.assertFalse(unverified_ok)

            # Cache 8 verified variants -> capped at latest 6
            for i in range(8):
                ok = await cache_variant_on_analysis(
                    db,
                    self.uid,
                    self.source_id,
                    {
                        "variant_id": f"v{i}",
                        "parent_item_revision": "irev-1",
                        "verified": True,
                        "usability_level": "practice",
                        "stem": f"Counterfactual stem #{i}",
                    },
                )
                self.assertTrue(ok)

            cached = await get_cached_variants_for_source(db, self.uid, self.source_id)
            self.assertEqual(len(cached), 6)
            self.assertEqual([v["variant_id"] for v in cached], ["v2", "v3", "v4", "v5", "v6", "v7"])

            # Bump QuestionSource.item_revision -> old cached variants are invalidated automatically
            src = await db.get(QuestionSource, self.source_id)
            src.item_revision = "irev-2"
            await db.flush()

            after_bump = await get_cached_variants_for_source(db, self.uid, self.source_id)
            self.assertEqual(after_bump, [])

    async def test_latex_unicode_math_equivalence_real_m1_and_safety_guardrails(self):
        # Exact live v2 M1 strings (LaTeX vs Unicode + equivalent counterexample phrasing)
        step1_m1 = (
            "不必然存在。取 $f(0)=0$，并对 $0<x\\leq 1$ 定义 $f(x)=x-1$。"
            "此时 $f(0)=f(1)=0$，$f$ 在 $1$ 处连续，在 $(0,1)$ 内可导，"
            "但对所有 $x\\in(0,1)$ 都有 $f'(x)=1\\neq 0$。因此不存在所要求的 $\\xi$。"
        )
        step2_m1 = (
            "不必然存在。反例为 f(0)=0,且当 0<x≤1 时令 f(x)=x−1。"
            "该函数满足全部题设,但对任意 x∈(0,1),均有 f′(x)=1≠0。"
        )
        self.assertTrue(_answers_equivalent(step1_m1, step2_m1))
        self.assertTrue(_answers_equivalent(step2_m1, step1_m1))

        # Additional positive LaTeX <-> Unicode equivalence cases
        self.assertTrue(_answers_equivalent("$f(x) = x^2 - 1$", "f(x)=x²−1"))
        self.assertTrue(_answers_equivalent("$\\dfrac{1}{2}$", "0.5"))
        self.assertTrue(_answers_equivalent("$\\tfrac{2}{4}$", "50%"))
        self.assertTrue(_answers_equivalent("$\\sqrt{2}$", "√2"))
        self.assertTrue(
            _answers_equivalent(
                "存在 $\\xi = \\frac{1}{2}$ 使得 $f'(\\xi) = 0$",
                "存在 ξ = 0.5 满足 f′(ξ)=0",
            )
        )
        self.assertTrue(_answers_equivalent("$O(n \\log n)$", "O(n log n)"))

        # CRITICAL SAFETY GUARDRAILS: genuinely different answers MUST still fail
        self.assertFalse(_answers_equivalent("必然存在", "不必然存在"))
        self.assertFalse(
            _answers_equivalent(
                "必然存在。因为 $f(0)=f(1)=0$ 且在 $(0,1)$ 可导。",
                step2_m1,
            )
        )
        self.assertFalse(_answers_equivalent("结论成立", "结论不成立"))
        self.assertFalse(_answers_equivalent("1/2", "3/5"))
        self.assertFalse(_answers_equivalent("x=2", "x=3"))
        self.assertFalse(_answers_equivalent("解得 x=2", "解得 x=3"))
        self.assertFalse(_answers_equivalent("x=2, y=3", "x=2, y=4"))
        self.assertFalse(_answers_equivalent("A", "B"))
        mcq_opts = _parse_options(["A. 1/2", "B. 3/5", "C. 1/3", "D. 2/5"])
        self.assertFalse(_answers_equivalent("A", "B", options=mcq_opts))
        self.assertFalse(_answers_equivalent("f(x)=x", "f(x)=x^2"))
        self.assertFalse(_answers_equivalent("$f(x)=x$", "$f(x)=x^2$"))
        self.assertFalse(
            _answers_equivalent(
                "不必然存在。取 $f(0)=0$，当 $0<x\\leq 1$ 时 $f(x)=x$。",
                "不必然存在。取 f(0)=0，当 0<x≤1 时 f(x)=x²。",
            )
        )
        self.assertFalse(_answers_equivalent("f(x)=x^2", "f(x)=x^2+1"))
        self.assertFalse(_answers_equivalent("$f(x)=\\sin(x)$", "$f(x)=\\sin(x)+1$"))
        self.assertFalse(_answers_equivalent("$O(n \\log n)$", "$O(n^2)$"))
        self.assertFalse(
            _answers_equivalent(
                "不必然存在，因为 $f'(x)=0$。",
                "不必然存在，因为 f′(x)≠0。",
            )
        )

        # End-to-end JIT verification with exact M1 strings preserves displayed LaTeX untouched
        provider = _make_provider([
            {
                "stem": (
                    "设函数 $f(x)$ 在 $(0,1]$ 上连续、在 $(0,1)$ 内可导，且满足 $f(0)=f(1)=0$，"
                    "仅去掉左端点 $x=0$ 处的连续性条件。试问是否必然存在 $\\xi\\in(0,1)$ 使 $f'(\\xi)=0$？"
                    "请给出判断与证明或反例。"
                ),
                "format": "short_answer",
                "options": [],
                "kept_conditions": ["在 (0,1] 上连续", "在 (0,1) 内可导", "f(0)=f(1)=0"],
                "changed_conditions": ["去掉左端点 x=0 处的连续性条件"],
                "expected_shift": "结论由必然存在变为不必然存在，可构造分段反例说明",
                "proposed_answer": step1_m1,
                "rubric": "给出明确判断，并构造满足全部保留条件但导数恒不为 0 的反例",
                "answer_explanation": step1_m1,
            },
            {
                "independent_answer": step2_m1,
                "reasoning": "分段函数满足在 (0,1] 连续、(0,1) 可导且端点值为 0，但导数恒为 1。",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        variant = await generate_jit_counterfactual_variant(
            provider,
            source={
                "stem": "设 $f(x)$ 在 $[0,1]$ 上连续、在 $(0,1)$ 内可导，且 $f(0)=f(1)=0$，是否必然存在 $\\xi\\in(0,1)$ 使 $f'(\\xi)=0$？",
                "official_answer": "必然存在，由罗尔定理直接可得。",
            },
            goal="minimal_counterfactual",
        )
        self.assertTrue(variant["verified"])
        self.assertEqual(variant["verification_note"], "verified")
        self.assertEqual(variant["usability_level"], "practice")
        # Displayed proposed_answer must NEVER be mutated by comparison normalizer
        self.assertEqual(variant["proposed_answer"], step1_m1)

        # Step 1 prompt for minimal_counterfactual must require a 100% self-contained student stem
        step1_prompt = provider.chat.call_args_list[0].args[0][0]["content"]
        self.assertIn("100% self-contained", step1_prompt)
        self.assertIn("kept_conditions", step1_prompt)
        self.assertIn("changed_conditions", step1_prompt)
        self.assertIn("原题", step1_prompt)


class TargetedPracticeAndQuizSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "practice.db")
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.factory.begin() as db:
            owner = User(username="prac-owner", email="prac-owner@example.test", hashed_password="hash")
            other = User(username="prac-other", email="prac-other@example.test", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other_uid = int(owner.id), int(other.id)

            mat = Material(user_id=self.uid, title="概率论教材", content="第1章 条件概率与全概率")
            db.add(mat)
            await db.flush()
            self.material_id = int(mat.id)

            ch = Chapter(material_id=self.material_id, title="条件概率", content="条件概率与全概率公式")
            db.add(ch)
            await db.flush()
            self.chapter_id = int(ch.id)

        # Build the 9-exercise fixture: Q1..Q8 are number-swaps, Q9 flips a decisive condition
        self.nine_exercises = [
            Exercise(
                prompt=f"{i}. 袋中有{i + 2}个红球和{i + 1}个蓝球，不放回依次抽两次，已知第一次为红，求第二次为红的概率？",
                line=i * 10,
            )
            for i in range(1, 9)
        ] + [
            Exercise(
                prompt="9. 袋中有3个红球和2个蓝球，不放回依次抽两次，第一次不看颜色，求第二次为红的概率？",
                line=90,
            )
        ]

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def _seed_nine_sources(self, *, with_tier1: bool = False):
        async with self.factory.begin() as db:
            ids: list[int] = []
            for idx, ex in enumerate(self.nine_exercises, start=1):
                src = QuestionSource(
                    user_id=self.uid,
                    source_kind="textbook",
                    source_id=self.material_id,
                    chapter_id=self.chapter_id,
                    source_revision="srev-9",
                    locator=f"item:{idx}",
                    part_path="",
                    item_no=str(idx),
                    item_revision=f"irev-{idx}",
                    stem=ex.prompt,
                    official_answer=None if idx == 9 else f"{idx + 1}/{2 * idx + 2}",
                    answer_origin="none" if idx == 9 else "official_key",
                    line_no=ex.line,
                    usability_level="practice" if idx == 9 else "verifiable",
                )
                db.add(src)
                await db.flush()
                ids.append(int(src.id))
                if with_tier1:
                    is_q9 = idx == 9
                    db.add(
                        QuestionAnalysis(
                            user_id=self.uid,
                            question_source_id=int(src.id),
                            item_revision=f"irev-{idx}",
                            tier="tier1_scan",
                            analyzer_version="v1",
                            status="ready",
                            usability_level="practice" if is_q9 else "verifiable",
                            capability_tag="unobserved_first_total_prob" if is_q9 else "known_first_conditional_prob",
                            structural_signature=(
                                "without_replacement_first_color_unobserved"
                                if is_q9
                                else "without_replacement_known_first_red"
                            ),
                            novel_vs_sibling=(idx in (1, 9)),
                            payload_json={"condition_flip": is_q9},
                        )
                    )
            return ids

    async def test_explain_first_returns_zero_items(self):
        await self._seed_nine_sources(with_tier1=True)
        async with self.factory() as db:
            plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=3,
                explain_first=True,
            )
        self.assertEqual(plan["items"], [])
        self.assertEqual(plan["count"], 0)
        self.assertEqual(plan["shortage_reason"], "explain_first")

    async def test_formal_mode_refuses_jit_and_reports_practice_fallback(self):
        await self._seed_nine_sources(with_tier1=False)
        # Add only 1 reserved source while requesting count=3
        async with self.factory.begin() as db:
            reserved = QuestionSource(
                user_id=self.uid,
                source_kind="exam",
                source_id=self.material_id,
                chapter_id=self.chapter_id,
                source_revision="srev-res",
                locator="reserved:1",
                part_path="",
                item_no="R1",
                item_revision="irev-res-1",
                stem="【正式保留题】某质检批有5件正品3件次品，不放回抽2件且不看第1件，求第2件正品概率。",
                official_answer="5/8",
                answer_origin="official_key",
                usability_level="reserved",
            )
            db.add(reserved)

        provider = _make_provider([])
        async with self.factory() as db:
            plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=3,
                mode="formal",
                generate_counterfactual=True,
                provider_override=provider,
                sessions=self.factory,
            )
        self.assertEqual(plan["mode"], "formal")
        self.assertEqual(plan["count"], 1)
        self.assertEqual(plan["shortage_reason"], "needs_question")
        self.assertTrue(plan["practice_fallback_available"])
        self.assertEqual(plan["generated_variant_count"], 0)
        self.assertEqual(provider.chat.await_count, 0)
        self.assertEqual(plan["items"][0]["usability_level"], "reserved")
        self.assertNotIn("official_answer", plan["items"][0])
        self.assertNotIn("tier2_summary", plan["items"][0])

    async def test_nine_item_fixture_selects_q9_without_generating_new_questions(self):
        # Case A: With Tier 1 scan
        await self._seed_nine_sources(with_tier1=True)
        async with self.factory() as db:
            plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=2,
                mode="practice",
            )
        self.assertEqual(plan["count"], 2)
        self.assertEqual(plan["generated_variant_count"], 0)
        item_nos = [it["item_no"] for it in plan["items"]]
        self.assertIn("9", item_nos)
        # Q9 has no official key yet -> smooth practice mode with guided_self_check
        q9_item = next(it for it in plan["items"] if it["item_no"] == "9")
        self.assertEqual(q9_item["grading_mode"], "guided_self_check")
        self.assertFalse(q9_item["has_official_key"])
        self.assertTrue(plan["plan_id"].startswith("plan_"))
        self.assertTrue(plan["revision"].startswith("rev_"))

    async def test_nine_item_fixture_deterministic_without_tier1_selects_q9(self):
        await self._seed_nine_sources(with_tier1=False)
        async with self.factory() as db:
            plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=2,
                mode="practice",
            )
        item_nos = [it["item_no"] for it in plan["items"]]
        self.assertIn("9", item_nos)
        self.assertEqual(plan["items"][0]["item_no"], "9")
        self.assertEqual(plan["generated_variant_count"], 0)

    async def test_cold_start_syncs_tier0_and_plans_immediately(self):
        async def fake_sync(db, user_id, material, *, chapter=None, source_kind=None):
            src = QuestionSource(
                user_id=user_id,
                source_kind=source_kind or "textbook",
                source_id=int(material.id),
                chapter_id=int(chapter.id) if chapter else None,
                source_revision="cold-1",
                locator="item:1",
                part_path="",
                item_no="1",
                item_revision="cold-item-1",
                stem="冷启动题：不放回抽签两次且不看首签，第二次中签概率是多少？",
                answer_origin="none",
                usability_level="practice",
            )
            db.add(src)
            await db.flush()
            return [src]

        fake_mod = types.ModuleType("app.services.question_source_service")
        fake_mod.sync_material_question_sources = fake_sync
        with patch.dict(sys.modules, {"app.services.question_source_service": fake_mod}):
            async with self.factory.begin() as db:
                plan = await plan_targeted_practice(
                    db,
                    self.uid,
                    material_id=self.material_id,
                    chapter_id=self.chapter_id,
                    count=2,
                    mode="practice",
                )
        self.assertTrue(plan["cold_start_used"])
        self.assertEqual(plan["count"], 1)
        self.assertEqual(plan["items"][0]["grading_mode"], "guided_self_check")

    async def test_chapter_quiz_select_representative_exercises_includes_q9_and_tail_q120(self):
        # Without Tier 1: limit=3 and limit=5 MUST include Q9 (line 90), NOT blindly exercises[:5]!
        async with self.factory() as db:
            selected_det = await _select_representative_exercises(
                db, self.uid, self.material_id, self.chapter_id, self.nine_exercises, limit=5
            )
        self.assertTrue(any("第一次不看颜色" in item["question"] for item in selected_det))
        self.assertTrue(any(item["line"] == 90 for item in selected_det))

        # With Tier 1: Q9 is prioritized and enriched with Tier 1 tags
        await self._seed_nine_sources(with_tier1=True)
        async with self.factory() as db:
            selected_t1 = await _select_representative_exercises(
                db, self.uid, self.material_id, self.chapter_id, self.nine_exercises, limit=3
            )
        self.assertTrue(any("第一次不看颜色" in item["question"] for item in selected_t1))
        q9_entry = next(item for item in selected_t1 if "第一次不看颜色" in item["question"])
        self.assertEqual(q9_entry["capability_tag"], "unobserved_first_total_prob")
        self.assertTrue(q9_entry["novel_vs_sibling"])

        # Tail test: 120 exercises -> Q120 is reachable instead of dropped after index 5
        exercises_120 = [
            Exercise(prompt=f"{i}. 已知变量x={i}，计算基础定积分 #{i}？", line=i)
            for i in range(1, 120)
        ] + [
            Exercise(prompt="120. 若改为反常积分且下限趋于无穷，收敛判别条件如何变化？", line=120)
        ]
        async with self.factory() as db:
            selected_120 = await _select_representative_exercises(
                db, self.uid, None, None, exercises_120, limit=12
            )
        self.assertEqual(len(selected_120), 12)
        self.assertTrue(any(item["line"] == 120 for item in selected_120))

        # Reserved items are excluded from chapter quiz exercise selection
        async with self.factory.begin() as db:
            db.add(
                QuestionSource(
                    user_id=self.uid,
                    source_kind="exam",
                    source_id=self.material_id,
                    chapter_id=self.chapter_id,
                    source_revision="srev-res-quiz",
                    locator="item:reserved-quiz",
                    part_path="",
                    item_no="R99",
                    item_revision="irev-res-quiz",
                    stem="保留测验题：绝不能泄露到章节练习",
                    official_answer="secret",
                    answer_origin="official_key",
                    line_no=999,
                    usability_level="reserved",
                )
            )
        async with self.factory() as db:
            selected_after_res = await _select_representative_exercises(
                db, self.uid, self.material_id, self.chapter_id, self.nine_exercises, limit=12
            )
        self.assertFalse(any("绝不能泄露" in item["question"] for item in selected_after_res))

    async def test_practice_plan_jit_counterfactual_and_originals_only_guard(self):
        await self._seed_nine_sources(with_tier1=True)
        provider = _make_provider([
            {
                "stem": "袋中有3个红球和2个蓝球，改为有放回抽两次且已知第一次为红，求第二次为红的概率并说明理由。",
                "format": "short_answer",
                "kept_conditions": ["3红2蓝", "已知第一次为红"],
                "changed_conditions": ["不放回改为有放回"],
                "expected_shift": "概率变为 3/5",
                "proposed_answer": "3/5",
                "rubric": "说明放回使两次抽样独立",
                "answer_explanation": "独立事件概率仍为 3/5",
            },
            {
                "independent_answer": "3/5",
                "reasoning": "有放回抽样独立，第二次红球概率 3/5",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        # originals_only=True must NOT invoke provider
        async with self.factory() as db:
            orig_plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=2,
                mode="practice",
                originals_only=True,
                generate_counterfactual=True,
                provider_override=provider,
            )
        self.assertEqual(orig_plan["generated_variant_count"], 0)
        self.assertEqual(provider.chat.await_count, 0)

        # originals_only=False with generate_counterfactual=True generates verified practice variant
        async with self.factory() as db:
            jit_plan = await plan_targeted_practice(
                db,
                self.uid,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                count=2,
                mode="practice",
                originals_only=False,
                generate_counterfactual=True,
                provider_override=provider,
            )
        self.assertEqual(jit_plan["generated_variant_count"], 1)
        self.assertEqual(jit_plan["count"], 2)
        variants = [it for it in jit_plan["items"] if it["is_variant"]]
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0]["usability_level"], "practice")
        self.assertFalse(variants[0]["grants_formal_mastery"])


class QuestionDistillationRouterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "router.db")
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(distillation_router)

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return SimpleNamespace(id=x_user)

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        )

        async with self.factory.begin() as db:
            a = User(username="rt-owner", email="rt-owner@example.test", hashed_password="hash")
            b = User(username="rt-other", email="rt-other@example.test", hashed_password="hash")
            db.add_all([a, b])
            await db.flush()
            self.uid, self.other_uid = int(a.id), int(b.id)
            mat = Material(user_id=self.uid, title="OS 408 真题")
            db.add(mat)
            await db.flush()
            self.material_id = int(mat.id)

            normal_src = QuestionSource(
                user_id=self.uid,
                source_kind="exam",
                source_id=self.material_id,
                source_revision="rev1",
                locator="item:1",
                part_path="",
                item_no="1",
                item_revision="irev-normal",
                stem="进程按相反顺序请求互斥不可剥夺资源是否会死锁？",
                official_answer="可能发生死锁",
                answer_origin="official_key",
                usability_level="verifiable",
            )
            reserved_src = QuestionSource(
                user_id=self.uid,
                source_kind="exam",
                source_id=self.material_id,
                source_revision="rev1",
                locator="item:reserved",
                part_path="",
                item_no="R1",
                item_revision="irev-reserved",
                stem="SECRET_RESERVED_STEM_XYZ",
                official_answer="SECRET_RESERVED_ANSWER_XYZ",
                answer_origin="official_key",
                usability_level="reserved",
            )
            db.add_all([normal_src, reserved_src])
            await db.flush()
            self.normal_id, self.reserved_id = int(normal_src.id), int(reserved_src.id)

            db.add_all([
                QuestionAnalysis(
                    user_id=self.uid,
                    question_source_id=self.normal_id,
                    item_revision="irev-normal",
                    tier="tier2_deep",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    payload_json={"direct_target": "死锁四条件"},
                ),
                QuestionAnalysis(
                    user_id=self.uid,
                    question_source_id=self.reserved_id,
                    item_revision="irev-reserved",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="reserved",
                    capability_tag="deadlock_transfer",
                    structural_signature="reserved_sig",
                    novel_vs_sibling=True,
                    payload_json={"rubric": "TEACHER_SECRET_RUBRIC_999", "safe_flag": True},
                ),
                QuestionAnalysis(
                    user_id=self.uid,
                    question_source_id=self.reserved_id,
                    item_revision="irev-reserved",
                    tier="tier2_deep",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="reserved",
                    payload_json={"rubric": "TEACHER_SECRET_RUBRIC_999"},
                ),
            ])

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_sources_endpoint_ownership_and_reserved_anti_leakage(self):
        # Cross-user access is strictly blocked with 404
        foreign = await self.client.get(
            f"/api/question-distillation/materials/{self.material_id}/sources",
            headers={"x-user": str(self.other_uid)},
        )
        self.assertEqual(foreign.status_code, 404)

        resp = await self.client.get(
            f"/api/question-distillation/materials/{self.material_id}/sources",
            headers={"x-user": str(self.uid)},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        raw_text = resp.text
        self.assertNotIn("TEACHER_SECRET_RUBRIC_999", raw_text)
        self.assertNotIn("SECRET_RESERVED_ANSWER_XYZ", raw_text)
        self.assertNotIn("SECRET_RESERVED_STEM_XYZ", raw_text)
        data = resp.json()
        self.assertEqual(len(data["sources"]), 2)
        res_item = next(s for s in data["sources"] if s["id"] == self.reserved_id)
        self.assertTrue(res_item["reserved_redacted"])
        self.assertIsNone(res_item["official_answer"])

    async def test_variant_endpoint_blocks_reserved_and_caches_verified(self):
        # Reserved item cannot generate practice variants
        blocked = await self.client.post(
            f"/api/question-distillation/sources/{self.reserved_id}/variant",
            headers={"x-user": str(self.uid)},
            json={"goal": "minimal_counterfactual"},
        )
        self.assertEqual(blocked.status_code, 409)

        provider = _make_provider([
            {
                "stem": "若改为按资源编号从小到大申请互斥不可剥夺资源，是否还会死锁？",
                "format": "short_answer",
                "kept_conditions": ["互斥", "不可剥夺"],
                "changed_conditions": ["按资源编号递增顺序申请"],
                "expected_shift": "不再死锁，因为破坏了循环等待",
                "proposed_answer": "不会发生死锁，因为破坏了循环等待条件",
                "rubric": "说明破坏了哪一个死锁必要条件",
                "answer_explanation": "有序资源分配打破循环等待。",
            },
            {
                "independent_answer": "不会发生死锁，因为按顺序申请破坏了循环等待",
                "reasoning": "无环等待，不会死锁",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        with patch(
            "app.routers.question_distillation.AIProviderFactory.create_provider",
            AsyncMock(return_value=provider),
        ):
            ok = await self.client.post(
                f"/api/question-distillation/sources/{self.normal_id}/variant",
                headers={"x-user": str(self.uid)},
                json={"goal": "minimal_counterfactual"},
            )
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertTrue(body["cached"])
        self.assertTrue(body["variant"]["verified"])
        self.assertEqual(body["variant"]["usability_level"], "practice")
        self.assertFalse(body["variant"]["grants_formal_mastery"])

    async def test_practice_plan_endpoint_modes_and_ownership(self):
        foreign = await self.client.post(
            "/api/question-distillation/practice/plan",
            headers={"x-user": str(self.other_uid)},
            json={"material_id": self.material_id, "count": 2},
        )
        self.assertEqual(foreign.status_code, 404)

        explain = await self.client.post(
            "/api/question-distillation/practice/plan",
            headers={"x-user": str(self.uid)},
            json={"material_id": self.material_id, "explain_first": True},
        )
        self.assertEqual(explain.status_code, 200)
        self.assertEqual(explain.json()["shortage_reason"], "explain_first")
        self.assertEqual(explain.json()["items"], [])

        formal = await self.client.post(
            "/api/question-distillation/practice/plan",
            headers={"x-user": str(self.uid)},
            json={"material_id": self.material_id, "count": 2, "mode": "formal"},
        )
        self.assertEqual(formal.status_code, 200)
        formal_data = formal.json()
        self.assertEqual(formal_data["count"], 1)
        self.assertEqual(formal_data["shortage_reason"], "needs_question")
        self.assertTrue(formal_data["practice_fallback_available"])

    async def test_sync_analyze_and_dispute_endpoints_respect_ownership_and_redaction(self):
        fake_src_mod = types.ModuleType("app.services.question_source_service")

        async def _fake_sync(db, user_id, material, *, chapter=None, source_kind=None):
            src = await db.get(QuestionSource, self.normal_id)
            return [src] if src is not None else []

        async def _fake_progress(db, user_id, material_id, *, chapter_id=None):
            return {"total_sources": 2, "indexed_count": 2, "tier1_scanned_count": 1}

        fake_src_mod.sync_material_question_sources = _fake_sync
        fake_src_mod.get_question_source_progress = _fake_progress

        fake_dist_mod = types.ModuleType("app.services.question_distillation_service")

        async def _fake_tier1(sessions, user_id, sources, *, provider_override=None, force=False):
            return {"scanned": len(sources), "status": "ok"}

        async def _fake_tier2(
            sessions,
            user_id,
            question_source_id,
            *,
            chapter_distillation_text="",
            provider_override=None,
            force=False,
        ):
            return {
                "question_source_id": question_source_id,
                "status": "ready",
                "rubric": "TEACHER_SECRET_RUBRIC_999",
                "official_answer": "SECRET_RESERVED_ANSWER_XYZ",
                "safe_meta": "ok",
            }

        async def _fake_report(
            db,
            user_id,
            question_source_id,
            *,
            reason_code,
            note="",
            corrected_answer=None,
            alternative_solution=None,
        ):
            return {"question_source_id": question_source_id, "dispute_state": "disputed", "reason_code": reason_code}

        async def _fake_resolve(
            db,
            user_id,
            question_source_id,
            *,
            action,
            corrected_answer=None,
            note="",
        ):
            return {"question_source_id": question_source_id, "dispute_state": "resolved_valid", "action": action}

        fake_dist_mod.run_tier1_question_scan = _fake_tier1
        fake_dist_mod.ensure_tier2_deep_analysis = _fake_tier2
        fake_dist_mod.report_question_dispute = _fake_report
        fake_dist_mod.resolve_question_dispute = _fake_resolve

        with patch.dict(
            sys.modules,
            {
                "app.services.question_source_service": fake_src_mod,
                "app.services.question_distillation_service": fake_dist_mod,
            },
        ):
            sync_resp = await self.client.post(
                f"/api/question-distillation/materials/{self.material_id}/sync",
                headers={"x-user": str(self.uid)},
                json={"run_tier1": True},
            )
            self.assertEqual(sync_resp.status_code, 200, sync_resp.text)
            self.assertEqual(sync_resp.json()["synced_count"], 1)
            self.assertEqual(sync_resp.json()["tier1_result"]["scanned"], 1)

            # Analyze reserved source redacts teacher-only rubric & answer
            an_res = await self.client.post(
                f"/api/question-distillation/sources/{self.reserved_id}/analyze",
                headers={"x-user": str(self.uid)},
                json={},
            )
            self.assertEqual(an_res.status_code, 200, an_res.text)
            self.assertNotIn("TEACHER_SECRET_RUBRIC_999", an_res.text)
            self.assertNotIn("SECRET_RESERVED_ANSWER_XYZ", an_res.text)
            self.assertTrue(an_res.json()["reserved_redacted"])

            # Dispute & resolve endpoints
            disp = await self.client.post(
                f"/api/question-distillation/sources/{self.normal_id}/dispute",
                headers={"x-user": str(self.uid)},
                json={"reason_code": "wrong_answer", "note": "Key typo"},
            )
            self.assertEqual(disp.status_code, 200, disp.text)
            self.assertEqual(disp.json()["dispute_state"], "disputed")

            res = await self.client.post(
                f"/api/question-distillation/sources/{self.normal_id}/dispute/resolve",
                headers={"x-user": str(self.uid)},
                json={"action": "confirm_valid", "note": "Verified"},
            )
            self.assertEqual(res.status_code, 200, res.text)
            self.assertEqual(res.json()["action"], "confirm_valid")

            # Foreign user cannot dispute
            foreign_disp = await self.client.post(
                f"/api/question-distillation/sources/{self.normal_id}/dispute",
                headers={"x-user": str(self.other_uid)},
                json={"reason_code": "wrong_answer"},
            )
            self.assertEqual(foreign_disp.status_code, 404)


class V2LiveFeedbackRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "v2_reg.db")
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            user = User(
                username="v2-owner",
                email="v2@example.com",
                hashed_password="x",
            )
            db.add(user)
            await db.flush()
            self.uid = int(user.id)
            mat = Material(
                user_id=self.uid,
                title="中值定理题库.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 题1\n2. 题2\n3. 题3\n4. 题4",
            )
            db.add(mat)
            await db.flush()
            self.mat_id = int(mat.id)
            sources = [
                QuestionSource(
                    user_id=self.uid,
                    source_id=self.mat_id,
                    source_kind="exam",
                    source_revision="v1",
                    item_revision=f"rev-{i}",
                    locator=f"q{i}",
                    part_path="",
                    item_no=str(i),
                    stem=stem,
                    options_json=[],
                    usability_level="practice",
                    is_active=True,
                )
                for i, stem in enumerate([
                    "设 $f(x)$ 在 $[a,b]$ 连续，验证拉格朗日中值定理。",
                    "设 $x>0$，证明 $\\frac{x}{1+x}<\\ln(1+x)<x$。",
                    "设 $f(x)$ 二阶可导且 $f(0)=f(1)=f(2)=0$，求 $f''(\\xi)=0$ 的最少根数。",
                    "求 $x^3-3x+1=0$ 的实根个数。",
                ], 1)
            ]
            db.add_all(sources)
            await db.flush()
            self.sources = sources
            for src, cap, sig in zip(
                sources,
                ["拉格朗日中值定理", "微分不等式", "罗尔定理零点计数", "导数零点与单调性"],
                ["端点值差与导数关系", "构造辅助函数求单调性", "反复应用罗尔定理", "极值符号判定实根"],
            ):
                db.add(QuestionAnalysis(
                    user_id=self.uid,
                    question_source_id=int(src.id),
                    item_revision=str(src.item_revision),
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    capability_tag=cap,
                    structural_signature=sig,
                    novel_vs_sibling=True,
                    payload_json={"key_condition": sig},
                ))

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_preserve_unicode_superscripts_and_latex_in_variant(self):
        provider = _make_provider([
            {
                "stem": "设 $f(x)=x^2$ 在 $[a,b]$ 满足 $b²-a²>0$，仅将开区间可导改为去掉一点导数，结论是否必然成立？",
                "format": "short_answer",
                "kept_conditions": ["闭区间 $[a,b]$ 连续", "$b²-a²>0$"],
                "changed_conditions": ["开区间 $(a,b)$ 处处可导改为在一点不可导"],
                "expected_shift": "结论由必然存在中值点变为可能不存在",
                "proposed_answer": "不必然成立，反例为 $f(x)=|x|$ 在 $[-1,1]$ 上，此时 $b²-a²=0$ 且无零导数点。",
                "rubric": "判断不必然成立并给出闭区间连续但内点不可导的反例。",
                "answer_explanation": "在 $[-1,1]$ 上 $f(x)=|x|$ 连续且 $b²-a²$ 型端点相等，但在 $x=0$ 不可导。",
            },
            {
                "independent_answer": "不必然成立，反例为 $f(x)=|x|$ 在 $[-1,1]$ 上。",
                "reasoning": "去掉内点可导性后中值定理可能失效，如 $f(x)=|x|$。",
                "conditions_sufficient": True,
                "issues": [],
            },
        ])
        variant = await generate_jit_counterfactual_variant(
            provider,
            source=None,
            chapter_knowledge="罗尔定理要求闭区间连续、开区间可导、端点值相等。",
            learner_wrong_answer="只要闭区间连续且端点相等，哪怕有一点不可导也一定有导数为零的点。",
            goal="minimal_counterfactual",
        )
        self.assertTrue(variant["verified"])
        self.assertEqual(variant["usability_level"], "practice")
        # Ensure NFKC did NOT corrupt b²-a² into b2-a2
        self.assertIn("b²-a²", variant["stem"])
        self.assertNotIn("b2-a2", variant["stem"])
        self.assertIn("b²-a²", variant["proposed_answer"])
        self.assertIn("b²-a²", variant["answer_explanation"])

    async def test_semantic_select_and_misconception_router(self):
        s0, s1, s2, s3 = self.sources
        sel_provider = _make_provider([
            {
                "selected": [
                    {"source_id": int(s0.id), "reason": "覆盖拉格朗日中值定理边界"},
                    {"source_id": int(s2.id), "reason": "覆盖罗尔定理高阶导数零点计数"},
                ],
                "dedup_rationale": "排除了与零点计数高度重叠的常规极值求根题，确保覆盖不同定理机制。",
            }
        ])
        async with self.factory() as db:
            plan = await plan_targeted_practice(
                db,
                user_id=self.uid,
                material_id=self.mat_id,
                target_goal="区分拉格朗日中值定理与罗尔定理零点计数",
                count=2,
                mode="practice",
                provider_override=sel_provider,
            )
            self.assertEqual(plan["count"], 2)
            self.assertEqual([it["question_source_id"] for it in plan["items"]], [int(s0.id), int(s2.id)])
            self.assertIn("排除了", plan["dedup_rationale"])

            # Misconception router: source match vs knowledge_card fallback
            route_provider = _make_provider([
                {"anchor_mode": "source", "source_id": int(s2.id), "reason": "直接考查罗尔定理根数下界"},
                {"anchor_mode": "knowledge_card", "source_id": None, "reason": "题库无柯西中值定理分母导数非零反例母题"},
            ])
            tier1_map = {}
            from sqlalchemy import select as sa_select
            rows = (await db.execute(sa_select(QuestionAnalysis))).scalars().all()
            for r in rows:
                tier1_map[int(r.question_source_id)] = r
            m1 = await match_anchor_for_misconception(
                route_provider,
                self.sources,
                tier1_map,
                learner_wrong_answer="f(x)有3个零点则f''(x)必有且仅有1个零点",
            )
            self.assertEqual(m1["anchor_mode"], "source")
            self.assertEqual(int(m1["anchor_source"].id), int(s2.id))

            m2 = await match_anchor_for_misconception(
                route_provider,
                self.sources,
                tier1_map,
                learner_wrong_answer="柯西中值定理只需 g(b)!=g(a)，不需要 g'(x)!=0",
            )
            self.assertEqual(m2["anchor_mode"], "knowledge_card")
            self.assertIsNone(m2["anchor_source"])
