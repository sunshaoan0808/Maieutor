"""Tests for multi-book complementary folder distillation & difficulty-stratified routing."""
from __future__ import annotations

from datetime import datetime
import json

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _configure_sqlite_connection
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.services.folder_distillation_service import (
    FOLDER_SYSTEM_PROMPT,
    FolderDistillationOutput,
    _synthesize_folder_lossless,
    export_folder_distillation_skill_md,
    folder_scope_key,
    get_folder_distillation_overview,
    list_folder_materials,
    normalize_collection_mode,
    normalize_difficulty_tier,
    run_folder_distillation,
)
from app.services.material_distillation_service import EXTRACTOR_VERSION

NOW = datetime(2026, 12, 31, 10, 0, 0)


class _CapturingChatProvider:
    """Stub chat provider that records every request and returns scripted JSON replies."""

    def __init__(self, replies: dict | list[dict]) -> None:
        self.model = "stub-folder-routing-model"
        self._replies = replies if isinstance(replies, list) else [replies]
        self.calls: list[dict] = []

    async def chat(self, messages, system_prompt=None, temperature=None, max_tokens=None):
        idx = min(len(self.calls), len(self._replies) - 1)
        self.calls.append({
            "messages": messages,
            "system_prompt": system_prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
        })
        return json.dumps(self._replies[idx], ensure_ascii=False)


# ---------------------------------------------------------------------------
# 1. Normalization & Schema Resilience
# ---------------------------------------------------------------------------


def test_chinese_difficulty_tier_and_collection_mode_normalization():
    # Foundation aliases
    assert normalize_difficulty_tier("基础入门") == "foundation"
    assert normalize_difficulty_tier("基础") == "foundation"
    assert normalize_difficulty_tier("零基础入门") == "foundation"
    assert normalize_difficulty_tier("foundation") == "foundation"

    # Intermediate aliases (including tricky "中高难度" containing "高难")
    assert normalize_difficulty_tier("中高难度") == "intermediate"
    assert normalize_difficulty_tier("中阶") == "intermediate"
    assert normalize_difficulty_tier("中等偏难") == "intermediate"
    assert normalize_difficulty_tier("中阶题型版") == "intermediate"
    assert normalize_difficulty_tier("intermediate") == "intermediate"

    # Advanced aliases
    assert normalize_difficulty_tier("拔高习题") == "advanced"
    assert normalize_difficulty_tier("拔高") == "advanced"
    assert normalize_difficulty_tier("高阶证明") == "advanced"
    assert normalize_difficulty_tier("考研压轴") == "advanced"
    assert normalize_difficulty_tier("advanced") == "advanced"

    # Mixed / tiered aliases
    assert normalize_difficulty_tier("阶梯综合") == "mixed"
    assert normalize_difficulty_tier("混合难度") == "mixed"
    assert normalize_difficulty_tier("基础到拔高") == "mixed"
    assert normalize_difficulty_tier("概念基础、习题拔高") == "mixed"
    assert normalize_difficulty_tier("mixed") == "mixed"

    # Fallback on unknown / empty
    assert normalize_difficulty_tier("") == "intermediate"
    assert normalize_difficulty_tier(None) == "intermediate"

    # Collection mode aliases
    assert normalize_collection_mode("sequential_chapters") == "sequential_chapters"
    assert normalize_collection_mode("单书分章") == "sequential_chapters"
    assert normalize_collection_mode("parallel_multi_source") == "parallel_multi_source"
    assert normalize_collection_mode("平行多书") == "parallel_multi_source"
    assert normalize_collection_mode("multi_book") == "parallel_multi_source"
    assert normalize_collection_mode("mixed") == "mixed"
    assert normalize_collection_mode("混合模式") == "mixed"

    # Direct Pydantic validation normalizes Chinese tiers & collection_mode
    parsed = FolderDistillationOutput.model_validate({
        "collection_mode": "多书对照",
        "summary_index": "三本高数资料分层互补。",
        "source_profiles": [
            {"material_id": 1, "title": "基础版", "difficulty_tier": "基础入门"},
            {"material_id": 2, "title": "中阶版", "difficulty_tier": "中高难度"},
            {"material_id": 3, "title": "拔高版", "difficulty_tier": "拔高习题"},
        ],
        "topic_routing_map": [
            {
                "topic": "中值定理",
                "recommended_sources": [
                    {"material_id": 1, "chapter_id": 10, "difficulty_tier": "基础入门"},
                    {"material_id": 2, "chapter_id": 20, "difficulty_tier": "中高难度"},
                    {"material_id": 3, "chapter_id": 30, "difficulty_tier": "拔高习题"},
                ],
            }
        ],
    })
    assert parsed.collection_mode == "parallel_multi_source"
    assert [sp.difficulty_tier for sp in parsed.source_profiles] == [
        "foundation",
        "intermediate",
        "advanced",
    ]
    assert [c.difficulty_tier for c in parsed.topic_routing_map[0].recommended_sources] == [
        "foundation",
        "intermediate",
        "advanced",
    ]


# ---------------------------------------------------------------------------
# 2. Parallel Multi-Book Folder End-to-End Synthesis, Grounding & Export
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_parallel_multi_book_folder_synthesis_grounding_overview_and_export(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'multi_book.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with sessions.begin() as db:
            db.add(User(id=1, username="learner", email="learner@test.invalid", hashed_password="x"))
            await db.flush()

            b1 = Material(
                id=101,
                user_id=1,
                title="高等数学 / 同济高数（基础直觉版）",
                file_type="pdf",
                doc_role="textbook",
                content="同济高等数学基础直觉版正文" * 20,
                content_status="ready",
            )
            b2 = Material(
                id=102,
                user_id=1,
                title="高等数学 / 考研高数讲义（中阶题型版）",
                file_type="pdf",
                doc_role="notes",
                content="考研高等数学中阶题型与方法归纳讲义" * 20,
                content_status="ready",
            )
            b3 = Material(
                id=103,
                user_id=1,
                title="高等数学 / 高数压轴与证明精选（拔高习题版）",
                file_type="pdf",
                doc_role="textbook",
                doc_role_source="manual",
                content="高等数学拔高证明与反例构造精选教材" * 20,
                content_status="ready",
            )
            db.add_all([b1, b2, b3])
            await db.flush()

            ch11 = Chapter(id=1001, material_id=101, title="第1章 极限与连续直觉", order_index=1, content="极限直觉正文" * 20)
            ch12 = Chapter(id=1002, material_id=101, title="第2章 微分中值定理几何意义", order_index=2, content="中值定理几何正文" * 20)
            ch21 = Chapter(id=2001, material_id=102, title="第1讲 极限计算七大题型", order_index=1, content="极限计算题型正文" * 20)
            ch22 = Chapter(id=2002, material_id=102, title="第2讲 中值定理辅助函数构造方法", order_index=2, content="辅助函数方法正文" * 20)
            ch31 = Chapter(id=3001, material_id=103, title="专题1 实数完备性与极限严格证明", order_index=1, content="实数完备性正文" * 20)
            ch32 = Chapter(id=3002, material_id=103, title="专题2 中值定理压轴证明与反例", order_index=2, content="压轴证明正文" * 20)
            db.add_all([ch11, ch12, ch21, ch22, ch31, ch32])
            await db.flush()

            db.add_all([
                # Book 1: foundation book + 2 chapters
                MaterialDistillation(
                    user_id=1, material_id=101, chapter_id=None,
                    scope="book", scope_key="book", source_hash="h_b1",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="重几何直觉与概念衔接，例题循序渐进，适合零基础建立图像感。",
                    payload_json={
                        "summary_index": "重几何直觉与概念衔接，例题循序渐进，适合零基础建立图像感。",
                        "mental_models": [{"name": "割线趋近切线", "mechanism": "用平均变化率过渡到瞬时变化率", "when_to_use": "理解导数与中值定理", "pitfalls": []}],
                        "difficulty_profile": {
                            "tier": "foundation",
                            "concept_depth": "重几何直觉与通俗引入",
                            "exercise_difficulty": "基础计算与入门验证题为主",
                            "audience_hint": "首次系统学习高等数学或需要重建直觉的读者",
                        },
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=101, chapter_id=1001,
                    scope="chapter", scope_key="ch:1001", source_hash="h_c11",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="用邻域图像解释极限趋近过程与连续性。",
                    payload_json={
                        "summary_index": "用邻域图像解释极限趋近过程与连续性。",
                        "difficulty_profile": {
                            "tier": "foundation",
                            "concept_depth": "直觉图解",
                            "exercise_difficulty": "基础",
                            "audience_hint": "入门",
                        },
                        "concepts": [{
                            "title": "函数连续性与极限存在关系",
                            "supports": "在一点连续要求极限存在且等于函数值",
                            "core_intuition": "图像在该点不断裂也不跳点",
                            "does_not_establish": ["极限存在不能直接推出函数在该点连续"],
                            "counterexample": {"text": "可去间断点处极限存在但不等于该点函数值", "origin": "model_derived"},
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=101, chapter_id=1002,
                    scope="chapter", scope_key="ch:1002", source_hash="h_c12",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="从水平切线直觉引入罗尔定理，再旋转坐标系得到拉格朗日中值定理。",
                    payload_json={
                        "summary_index": "从水平切线直觉引入罗尔定理，再旋转坐标系得到拉格朗日中值定理。",
                        "difficulty_profile": {
                            "tier": "foundation",
                            "concept_depth": "几何直觉",
                            "exercise_difficulty": "基础入门",
                            "audience_hint": "初学者",
                        },
                        "concepts": [{
                            "title": "拉格朗日中值定理几何意义",
                            "supports": "闭区间连续开区间可导推出至少存在一点切线平行于弦",
                            "core_intuition": "把拉格朗日斜弦放平就是罗尔定理",
                            "does_not_establish": ["不能推出满足条件的中值点唯一"],
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                # Book 2: intermediate book + 2 chapters
                MaterialDistillation(
                    user_id=1, material_id=102, chapter_id=None,
                    scope="book", scope_key="book", source_hash="h_b2",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="围绕高频计算题型与辅助函数模板系统归纳解题流程。",
                    payload_json={
                        "summary_index": "围绕高频计算题型与辅助函数模板系统归纳解题流程。",
                        "mental_models": [{"name": "题型特征触发模板", "mechanism": "根据表达式结构快速匹配泰勒/洛必达/辅助函数", "when_to_use": "中阶计算与常规证明", "pitfalls": []}],
                        "difficulty_profile": {
                            "tier": "intermediate",
                            "concept_depth": "概念精炼、聚焦解题接口",
                            "exercise_difficulty": "中阶常规考研题型",
                            "audience_hint": "已懂基础定义、需提升做题速度与套路识别的学习者",
                        },
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=102, chapter_id=2001,
                    scope="chapter", scope_key="ch:2001", source_hash="h_c21",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="系统梳理七类未定式极限与泰勒展开阶数选择技巧。",
                    payload_json={
                        "summary_index": "系统梳理七类未定式极限与泰勒展开阶数选择技巧。",
                        "difficulty_profile": {"tier": "intermediate", "concept_depth": "方法归纳", "exercise_difficulty": "中等", "audience_hint": "强化阶段"},
                        "concepts": [{
                            "title": "佩亚诺余项泰勒阶数匹配",
                            "supports": "加减抵消项须展开至首个非零同阶项",
                            "core_intuition": "像对表一样把分子分母对齐到同一精度",
                            "does_not_establish": ["不能用佩亚诺余项替代拉格朗日余项做全局不等式放缩"],
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=102, chapter_id=2002,
                    scope="chapter", scope_key="ch:2002", source_hash="h_c22",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="通过还原法与积分因子构造罗尔定理辅助函数。",
                    payload_json={
                        "summary_index": "通过还原法与积分因子构造罗尔定理辅助函数。",
                        "difficulty_profile": {"tier": "intermediate", "concept_depth": "技巧化", "exercise_difficulty": "中高", "audience_hint": "强化刷题"},
                        "concepts": [{
                            "title": "辅助函数还原法",
                            "supports": "将待证等式视作一阶微分方程反求原函数即可套用罗尔定理",
                            "core_intuition": "把目标等式倒推回某个函数的导数为零",
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                # Book 3: advanced book + 2 chapters
                MaterialDistillation(
                    user_id=1, material_id=103, chapter_id=None,
                    scope="book", scope_key="book", source_hash="h_b3",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="强调实数完备性公理、反例构造与高阶不等式压轴证明。",
                    payload_json={
                        "summary_index": "强调实数完备性公理、反例构造与高阶不等式压轴证明。",
                        "mental_models": [{"name": "条件削弱反例检验", "mechanism": "逐一撤去闭区间连续或端点条件以探测定理精确边界", "when_to_use": "压轴证明与概念辨析", "pitfalls": []}],
                        "difficulty_profile": {
                            "tier": "advanced",
                            "concept_depth": "严格 ε-δ 与实数完备性公理体系",
                            "exercise_difficulty": "高阶证明、竞赛与考研压轴题",
                            "audience_hint": "基础扎实、冲刺高分或深入严密证明的学习者",
                        },
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=103, chapter_id=3001,
                    scope="chapter", scope_key="ch:3001", source_hash="h_c31",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="从确界原理与闭区间套等价性严格重构极限理论。",
                    payload_json={
                        "summary_index": "从确界原理与闭区间套等价性严格重构极限理论。",
                        "difficulty_profile": {"tier": "advanced", "concept_depth": "公理化严密推导", "exercise_difficulty": "拔高", "audience_hint": "高阶冲刺"},
                        "concepts": [{
                            "title": "柯西收敛准则完备性本质",
                            "supports": "实数系中数列收敛当且仅当满足柯西准则",
                            "does_not_establish": ["在有理数集 Q 中柯西列未必收敛于 Q 内"],
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=103, chapter_id=3002,
                    scope="chapter", scope_key="ch:3002", source_hash="h_c32",
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="结合泰勒拉格朗日余项与双中值技巧攻克压轴证明题。",
                    payload_json={
                        "summary_index": "结合泰勒拉格朗日余项与双中值技巧攻克压轴证明题。",
                        "difficulty_profile": {"tier": "advanced", "concept_depth": "多定理联立证明", "exercise_difficulty": "压轴拔高", "audience_hint": "压轴突破"},
                        "concepts": [{
                            "title": "双中值定理区间分割",
                            "supports": "先分割区间或联立柯西与拉格朗日中值定理消去未知中值点",
                        }],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
            ])

        # Stub LLM intentionally mixes Chinese tiers, omits titles/chapter_titles on one entry,
        # and injects hallucinated material_id=99999, hallucinated chapter_id=88888,
        # plus cross-book chapter_id=2002 attached to material_id=101!
        stub_reply = {
            "collection_mode": "平行多书",
            "summary_index": "本文件夹收录三本不同难度的《高等数学》平行资料：同济基础版打直觉、考研讲义练题型、拔高版攻压轴证明。",
            "mental_models": [{
                "name": "直觉—题型—严密证明三阶螺旋",
                "mechanism": "先靠几何图像建立定理直觉，再用题型模板固化计算，最后用公理与反例锁死边界",
                "when_to_use": "多本高数资料协同自学时",
                "pitfalls": ["未懂直觉就直接硬啃压轴反例"],
            }],
            "concept_chain": ["极限直觉 -> 题型计算 -> 实数完备性与压轴证明"],
            "honest_limits": ["仅覆盖本文件夹已蒸馏的极限与微分中值定理部分"],
            "source_profiles": [
                {
                    "material_id": 101,
                    "title": "",  # omitted -> must backfill canonical DB display title!
                    "difficulty_tier": "基础入门",
                    "difficulty_note": "概念讲解重几何直觉，课后例题偏基础",
                    "style_tags": ["直觉图解", "循序渐进"],
                    "strengths": ["概念引入通俗", "几何意义清晰"],
                    "weak_or_brief_areas": ["压轴证明题训练较少"],
                },
                {
                    "material_id": 102,
                    "title": "考研高数讲义（中阶题型版）",
                    "difficulty_tier": "中高难度",
                    "difficulty_note": "概念精炼、题型方法归纳密集",
                    "style_tags": ["题型模板", "应试强化"],
                    "strengths": ["辅助函数构造方法系统"],
                    "weak_or_brief_areas": ["实数完备性公理推导略写"],
                },
                {
                    "material_id": 103,
                    "title": "高数压轴与证明精选（拔高习题版）",
                    "difficulty_tier": "拔高习题",
                    "difficulty_note": "概念严密且习题全为压轴与反例构造",
                    "style_tags": ["公理严密", "压轴训练"],
                    "strengths": ["双中值证明与边界反例扎实"],
                    "weak_or_brief_areas": ["不适合零基础直接首轮通读"],
                },
                {
                    "material_id": 99999,  # hallucinated -> must be dropped!
                    "title": "不存在的编造教材",
                    "difficulty_tier": "advanced",
                    "difficulty_note": "幻觉资料",
                },
            ],
            "topic_routing_map": [
                {
                    "topic": "微分中值定理",
                    "recommended_sources": [
                        {
                            "material_id": 101,
                            "chapter_id": 1002,
                            "title": "",  # omitted -> backfill!
                            "chapter_title": "",  # omitted -> backfill "第2章 微分中值定理几何意义"!
                            "difficulty_tier": "基础入门",
                            "best_for": "建立几何切线直觉",
                            "reason": "从水平切线旋转到斜弦，最易理解定理本质",
                        },
                        {
                            "material_id": 102,
                            "chapter_id": 2002,
                            "title": "考研高数讲义（中阶题型版）",
                            "chapter_title": "第2讲 中值定理辅助函数构造方法",
                            "difficulty_tier": "中高难度",
                            "best_for": "掌握常规辅助函数套路",
                            "reason": "还原法一步到位解决大多数中阶证明",
                        },
                        {
                            "material_id": 103,
                            "chapter_id": 3002,
                            "title": "高数压轴与证明精选（拔高习题版）",
                            "chapter_title": "专题2 中值定理压轴证明与反例",
                            "difficulty_tier": "拔高习题",
                            "best_for": "冲刺双中值与压轴证明",
                            "reason": "覆盖区间分割、拉格朗日余项放缩与反例构造",
                        },
                        {
                            "material_id": 99999,  # hallucinated material -> dropped!
                            "chapter_id": 999999,
                            "title": "编造教材",
                            "chapter_title": "编造章",
                            "difficulty_tier": "advanced",
                            "best_for": "不应留存",
                            "reason": "幻觉",
                        },
                    ],
                },
                {
                    "topic": "极限理论与严格证明",
                    "recommended_sources": [
                        {
                            "material_id": 101,
                            "chapter_id": 2002,  # cross-book chapter_id (belongs to 102, NOT 101!) -> cleared to None!
                            "title": "同济高数（基础直觉版）",
                            "chapter_title": "误挂的跨书章节",
                            "difficulty_tier": "基础入门",
                            "best_for": "极限概念直觉入门",
                            "reason": "先看直觉再上严密推导",
                        },
                        {
                            "material_id": 103,
                            "chapter_id": 88888,  # hallucinated chapter_id -> cleared to None!
                            "title": "高数压轴与证明精选（拔高习题版）",
                            "chapter_title": "编造的第99章",
                            "difficulty_tier": "拔高习题",
                            "best_for": "实数完备性严格证明",
                            "reason": "从确界与柯西准则彻底吃透收敛性",
                        },
                    ],
                },
            ],
            "perspectives_and_tensions": [
                {
                    "topic": "泰勒展开余项处理",
                    "viewpoints": [
                        {"material_id": 102, "title": "", "angle": "主推佩亚诺余项快速做局部极限抵消"},
                        {"material_id": 103, "title": "高数压轴与证明精选（拔高习题版）", "angle": "强调拉格朗日余项用于全局不等式与中值证明"},
                        {"material_id": 99999, "title": "幻觉书", "angle": "应被丢弃"},
                    ],
                    "synthesis": "局部求极限优先用佩亚诺余项对齐阶数，证明区间不等式必须切换拉格朗日余项。",
                }
            ],
        }
        provider = _CapturingChatProvider(stub_reply)

        res = await run_folder_distillation(
            sessions, 1, "高等数学", now=NOW, provider_override=provider, force=True,
        )
        assert res["status"] == "completed", res
        assert len(provider.calls) == 1

        # Verify enriched prompt input fed to LLM
        call = provider.calls[0]
        assert call["system_prompt"] == FOLDER_SYSTEM_PROMPT
        sent_payload = json.loads(call["messages"][0]["content"])
        assert sent_payload["folder_path"] == "高等数学"
        sent_by_mid = {item["material_id"]: item for item in sent_payload["materials"]}
        assert set(sent_by_mid.keys()) == {101, 102, 103}
        assert sent_by_mid[101]["doc_role"] == "textbook"
        assert sent_by_mid[102]["doc_role"] == "notes"
        assert sent_by_mid[103]["doc_role"] == "textbook"
        assert sent_by_mid[101]["difficulty_profile"]["tier"] == "foundation"
        assert sent_by_mid[102]["difficulty_profile"]["tier"] == "intermediate"
        assert sent_by_mid[103]["difficulty_profile"]["tier"] == "advanced"

        # Multi-chapter books MUST feed verified chapter_id + chapter_title + difficulty_profile!
        b1_chapters = sent_by_mid[101]["chapters"]
        assert [c["chapter_id"] for c in b1_chapters] == [1001, 1002]
        assert b1_chapters[0]["chapter_title"] == "第1章 极限与连续直觉"
        assert b1_chapters[0]["difficulty_profile"]["tier"] == "foundation"
        assert [c["chapter_id"] for c in sent_by_mid[102]["chapters"]] == [2001, 2002]
        assert [c["chapter_id"] for c in sent_by_mid[103]["chapters"]] == [3001, 3002]

        # Enriched concept points MUST preserve core_intuition, does_not_establish, and counterexample!
        b1_points_joined = "\n".join(sent_by_mid[101]["key_points"])
        assert "直觉：图像在该点不断裂也不跳点" in b1_points_joined
        assert "易误推：极限存在不能直接推出函数在该点连续" in b1_points_joined
        assert "反例：可去间断点处极限存在但不等于该点函数值" in b1_points_joined

        # Verify persisted DB payload + get_folder_distillation_overview
        async with sessions() as db:
            row = await db.scalar(
                select(MaterialDistillation).where(
                    MaterialDistillation.user_id == 1,
                    MaterialDistillation.scope == "folder",
                    MaterialDistillation.scope_key == folder_scope_key("高等数学"),
                )
            )
            assert row is not None
            saved = row.payload_json
            assert saved["collection_mode"] == "parallel_multi_source"
            assert [sp["material_id"] for sp in saved["source_profiles"]] == [101, 102, 103]
            assert saved["source_profiles"][0]["title"] == "同济高数（基础直觉版）"
            assert [sp["difficulty_tier"] for sp in saved["source_profiles"]] == [
                "foundation",
                "intermediate",
                "advanced",
            ]

            ov = await get_folder_distillation_overview(db, 1, "高等数学")
            assert ov["ready"] is True
            assert ov["progress"]["status"] == "completed"
            assert ov["progress"]["percent"] == 100
            assert "跨书择优路由" in ov["progress"]["detail"]

            # Both folder_synthesis and folder expose canonical fields
            synth = ov["folder_synthesis"]
            assert synth is not None
            assert synth["collection_mode"] == "parallel_multi_source"
            assert [sp["material_id"] for sp in synth["source_profiles"]] == [101, 102, 103]
            assert ov["folder"]["collection_mode"] == "parallel_multi_source"
            assert ov["folder"]["payload"]["collection_mode"] == "parallel_multi_source"

            # Verify topic_routing_map grounding: backfilled title/chapter_title, stripped 99999,
            # cleared invalid chapter_id=88888 and cross-book chapter_id=2002 to None!
            routes = {r["topic"]: r["recommended_sources"] for r in synth["topic_routing_map"]}
            mvt_sources = routes["微分中值定理"]
            assert [s["material_id"] for s in mvt_sources] == [101, 102, 103]
            assert mvt_sources[0]["title"] == "同济高数（基础直觉版）"
            assert mvt_sources[0]["chapter_id"] == 1002
            assert mvt_sources[0]["chapter_title"] == "第2章 微分中值定理几何意义"
            assert [s["difficulty_tier"] for s in mvt_sources] == ["foundation", "intermediate", "advanced"]

            lim_sources = routes["极限理论与严格证明"]
            assert len(lim_sources) == 2
            assert lim_sources[0]["material_id"] == 101
            assert lim_sources[0]["chapter_id"] is None
            assert lim_sources[0]["chapter_title"] == ""
            assert lim_sources[1]["material_id"] == 103
            assert lim_sources[1]["chapter_id"] is None
            assert lim_sources[1]["chapter_title"] == ""

            # Verify perspectives_and_tensions grounding
            tensions = synth["perspectives_and_tensions"]
            assert len(tensions) == 1
            vps = tensions[0]["viewpoints"]
            assert [vp["material_id"] for vp in vps] == [102, 103]
            assert vps[0]["title"] == "考研高数讲义（中阶题型版）"
            assert "拉格朗日余项" in tensions[0]["synthesis"]

            # Verify member summaries carry difficulty_profile
            by_mid = {m["material_id"]: m for m in ov["materials"]}
            assert by_mid[101]["difficulty_profile"]["tier"] == "foundation"
            assert by_mid[102]["difficulty_profile"]["tier"] == "intermediate"
            assert by_mid[103]["difficulty_profile"]["tier"] == "advanced"

            # Verify portable SKILL.md export renders all three multi-book sections cleanly
            md = export_folder_distillation_skill_md(ov)
            assert "### 各资料难度与擅长画像" in md
            assert "### 按知识点跨书择优路由（难度梯度）" in md
            assert "### 多书视角与口径对照" in md
            assert "同济高数（基础直觉版）" in md
            assert "第2章 微分中值定理几何意义" in md
            assert "基础入门" in md and "中阶进阶" in md and "拔高拓展" in md
            assert "融通结论：局部求极限优先用佩亚诺余项对齐阶数" in md
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 3. Supplementary Exam / Problem-Set Material Enrichment
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_folder_synthesis_enriches_exam_traps_while_keeping_list_folder_materials_consistent(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'with_exam.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with sessions.begin() as db:
            db.add(User(id=1, username="u_exam", email="u_exam@test.invalid", hashed_password="x"))
            await db.flush()
            db.add_all([
                Material(id=10, user_id=1, title="线代 / 线性代数基础教材", file_type="pdf", doc_role="textbook", content="教材" * 40, content_status="ready"),
                Material(id=11, user_id=1, title="线代 / 线性代数强化讲义", file_type="md", doc_role="notes", content="讲义" * 40, content_status="ready"),
                Material(id=12, user_id=1, title="线代 / 2025线性代数真题卷", file_type="pdf", doc_role="exam", content="真题" * 40, content_status="ready"),
            ])
            await db.flush()
            db.add_all([
                MaterialDistillation(
                    user_id=1, material_id=10, chapter_id=None, scope="document", scope_key="doc",
                    source_hash="h10", extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="线性空间与秩的基础推导。",
                    payload_json={"summary_index": "线性空间与秩的基础推导。", "concepts": [{"title": "矩阵的秩", "supports": "初等变换不改变矩阵秩"}]},
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=11, chapter_id=None, scope="document", scope_key="doc",
                    source_hash="h11", extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="特征值相似对角化强化题型。",
                    payload_json={"summary_index": "特征值相似对角化强化题型。", "concepts": [{"title": "相似对角化", "supports": "n个线性无关特征向量是充要条件"}]},
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=12, chapter_id=None, scope="exam", scope_key="exam",
                    source_hash="h12", extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="线代真题常考重根可对角化陷阱。",
                    payload_json={
                        "summary_index": "线代真题常考重根可对角化陷阱。",
                        "difficulty_profile": {"tier": "advanced", "concept_depth": "综合", "exercise_difficulty": "真题压轴", "audience_hint": "冲刺"},
                        "examiner_traps": ["看到重特征值就误判一定不可相似对角化"],
                        "if_then_heuristics": [{"trigger": "实对称矩阵出现重根", "strategy": "直接利用实对称必然正交对角化"}],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
            ])

        async with sessions() as db:
            _, default_mats = await list_folder_materials(db, 1, "线代")
            assert [m.id for m in default_mats] == [10, 11]  # exam remains excluded by default

        provider = _CapturingChatProvider({
            "collection_mode": "parallel_multi_source",
            "summary_index": "教材打基础、讲义练题型、真题卷校验命题陷阱。",
            "mental_models": [{"name": "秩与特征值双视角", "mechanism": "用几何重数校验代数重数", "when_to_use": "判断相似对角化", "pitfalls": []}],
            "concept_chain": ["矩阵的秩 -> 特征空间维数 -> 真题重根陷阱"],
            "honest_limits": ["仅覆盖本目录资料"],
            "source_profiles": [
                {"material_id": 10, "difficulty_tier": "foundation", "difficulty_note": "概念基础"},
                {"material_id": 11, "difficulty_tier": "intermediate", "difficulty_note": "中阶强化"},
                {"material_id": 12, "difficulty_tier": "advanced", "difficulty_note": "真题命题陷阱"},
            ],
            "topic_routing_map": [{
                "topic": "相似对角化",
                "recommended_sources": [
                    {"material_id": 11, "difficulty_tier": "intermediate", "best_for": "方法归纳", "reason": "系统总结判定条件"},
                    {"material_id": 12, "difficulty_tier": "advanced", "best_for": "避坑刷题", "reason": "专门训练重特征值命题陷阱"},
                ],
            }],
        })
        res = await run_folder_distillation(sessions, 1, "线代", now=NOW, provider_override=provider, force=True)
        assert res["status"] == "completed"

        sent = json.loads(provider.calls[0]["messages"][0]["content"])
        sent_by_mid = {x["material_id"]: x for x in sent["materials"]}
        assert 12 in sent_by_mid
        assert sent_by_mid[12]["doc_role"] == "exam"
        assert "看到重特征值就误判一定不可相似对角化" in sent_by_mid[12]["exam_summary"]["examiner_traps"]

        # Folder row MUST still anchor on a non-exam material (id=10) so overview reads it seamlessly!
        async with sessions() as db:
            ov = await get_folder_distillation_overview(db, 1, "线代")
            assert ov["progress"]["total_materials"] == 2
            assert ov["folder_synthesis"] is not None
            assert ov["folder_synthesis"]["collection_mode"] == "parallel_multi_source"
            assert [sp["material_id"] for sp in ov["folder_synthesis"]["source_profiles"]] == [10, 11, 12]
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 4. Legacy Cached scope="folder" Row Compatibility
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_legacy_cached_folder_row_loads_cleanly_with_safe_defaults(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy_folder.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with sessions.begin() as db:
            db.add(User(id=1, username="legacy_u", email="legacy@test.invalid", hashed_password="x"))
            await db.flush()
            db.add_all([
                Material(id=51, user_id=1, title="旧课程 / 01-导论.md", file_type="md", content="导论内容" * 30, content_status="ready"),
                Material(id=52, user_id=1, title="旧课程 / 02-进阶.md", file_type="md", content="进阶内容" * 30, content_status="ready"),
            ])
            await db.flush()
            db.add_all([
                MaterialDistillation(
                    user_id=1, material_id=51, chapter_id=None, scope="document", scope_key="doc",
                    source_hash="h51", extractor_version="v1", status="auto_verified",
                    summary_index="旧导论摘要", payload_json={"summary_index": "旧导论摘要"},
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=52, chapter_id=None, scope="document", scope_key="doc",
                    source_hash="h52", extractor_version="v1", status="auto_verified",
                    summary_index="旧进阶摘要", payload_json={"summary_index": "旧进阶摘要"},
                    created_at=NOW, updated_at=NOW,
                ),
                MaterialDistillation(
                    user_id=1, material_id=51, chapter_id=None, scope="folder",
                    scope_key=folder_scope_key("旧课程"), source_hash="legacy_hash",
                    extractor_version="v1", status="auto_verified",
                    summary_index="旧版跨篇总纲（无多书路由字段）",
                    payload_json={
                        "summary_index": "旧版跨篇总纲（无多书路由字段）",
                        "mental_models": [{"name": "旧心智模型", "mechanism": "串联导论与进阶", "when_to_use": "复习", "pitfalls": []}],
                        "concept_chain": ["导论 -> 进阶"],
                        "honest_limits": ["旧版范围"],
                        "folder_path": "旧课程",
                        "source_material_ids": [51, 52],
                        "source_material_titles": ["旧课程 / 01-导论.md", "旧课程 / 02-进阶.md"],
                    },
                    created_at=NOW, updated_at=NOW,
                ),
            ])

        async with sessions() as db:
            ov = await get_folder_distillation_overview(db, 1, "旧课程")
            assert ov["ready"] is True
            assert ov["folder"] is not None
            assert ov["folder_synthesis"] is not None

            # Safe defaults for legacy rows without multi-book fields
            assert ov["folder_synthesis"]["collection_mode"] == "sequential_chapters"
            assert ov["folder_synthesis"]["source_profiles"] == []
            assert ov["folder_synthesis"]["topic_routing_map"] == []
            assert ov["folder_synthesis"]["perspectives_and_tensions"] == []
            assert ov["folder"]["collection_mode"] == "sequential_chapters"
            assert ov["folder"]["payload"]["source_profiles"] == []
            assert ov["folder"]["payload"]["topic_routing_map"] == []
            assert ov["folder"]["payload"]["perspectives_and_tensions"] == []

            # Export SKILL.md works cleanly and omits empty multi-book sections
            md = export_folder_distillation_skill_md(ov)
            assert "旧心智模型" in md
            assert "旧版跨篇总纲（无多书路由字段）" in md
            assert "各资料难度与擅长画像" not in md
            assert "按知识点跨书择优路由（难度梯度）" not in md
            assert "多书视角与口径对照" not in md
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 5. Lossless Multi-Batch Map-Reduce Preservation for FolderDistillationOutput
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_folder_lossless_map_reduce_preserves_multi_book_routing_fields():
    items = [
        {"material_id": 1, "title": "书A", "summary": "基础" * 260, "key_points": ["极限直觉" * 40]},
        {"material_id": 2, "title": "书B", "summary": "中阶" * 260, "key_points": ["题型强化" * 40]},
        {"material_id": 3, "title": "书C", "summary": "拔高" * 260, "key_points": ["压轴证明" * 40]},
    ]
    batch1_reply = {
        "collection_mode": "parallel_multi_source",
        "summary_index": "批次1覆盖基础与中阶两本书。",
        "mental_models": [{"name": "基础到中阶桥接", "mechanism": "直觉转题型", "when_to_use": "一轮复习", "pitfalls": []}],
        "source_profiles": [{"material_id": 1, "title": "书A", "difficulty_tier": "基础入门"}],
        "topic_routing_map": [{"topic": "极限", "recommended_sources": [{"material_id": 1, "difficulty_tier": "基础入门", "best_for": "入门"}]}],
    }
    batch2_reply = {
        "collection_mode": "parallel_multi_source",
        "summary_index": "批次2覆盖拔高证明书。",
        "mental_models": [{"name": "反例检验", "mechanism": "削弱条件证边界", "when_to_use": "冲刺", "pitfalls": []}],
        "source_profiles": [{"material_id": 3, "title": "书C", "difficulty_tier": "拔高习题"}],
        "topic_routing_map": [{"topic": "极限", "recommended_sources": [{"material_id": 3, "difficulty_tier": "拔高习题", "best_for": "压轴"}]}],
        "perspectives_and_tensions": [{
            "topic": "极限定义",
            "viewpoints": [
                {"material_id": 1, "title": "书A", "angle": "图像直觉"},
                {"material_id": 3, "title": "书C", "angle": "ε-δ严密公理"},
            ],
            "synthesis": "先建立图像直觉再过渡到 ε-δ 证明",
        }],
    }
    # Test deterministic fallback merge when _max_depth=0 (forces lossless deterministic union after Map)
    provider = _CapturingChatProvider([batch1_reply, batch2_reply])
    merged, calls = await _synthesize_folder_lossless(
        provider,
        envelope={"folder_path": "高等数学"},
        list_key="materials",
        items=items,
        system_prompt=FOLDER_SYSTEM_PROMPT,
        timeout=30.0,
        reasoning_budget=4800,
        max_chars_override=1200,
        _depth=0,
        _max_depth=0,
    )
    assert calls >= 2
    assert merged["collection_mode"] == "parallel_multi_source"
    assert {sp["material_id"] for sp in merged["source_profiles"]} == {1, 3}
    assert len(merged["topic_routing_map"]) == 1
    assert {c["material_id"] for c in merged["topic_routing_map"][0]["recommended_sources"]} == {1, 3}
    assert len(merged["perspectives_and_tensions"]) == 1
