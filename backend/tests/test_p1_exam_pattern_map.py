"""Comprehensive unit & DB tests for P1-01 Cross-Exam Pattern Map & Interleaving Drill (B01)."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _configure_sqlite_connection
from app.models.material import Chapter, Material
from app.models.question import Question, QuizRecord, WrongQuestion
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services.exam_pattern_map_service import (
    build_exam_pattern_map,
    classify_question_relation,
    extract_exam_year,
    find_condition_flips,
    normalize_stem_fingerprint,
    plan_pattern_interleaving_practice,
)
from app.services.folder_distillation_service import get_folder_exam_pattern_map

NOW = datetime(2026, 12, 28, 9, 0, 0)


async def _make_db(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions.begin() as db:
        db.add_all([
            User(id=1, username="u1", email="u1@test.invalid", hashed_password="x"),
            User(id=2, username="u2", email="u2@test.invalid", hashed_password="x"),
        ])
    return engine, sessions


async def _add_source_with_tier1(
    db,
    *,
    user_id: int,
    material_id: int,
    stem: str,
    capability_tag: str,
    structural_signature: str,
    key_condition: str = "",
    source_kind: str = "exam",
    chapter_id: int | None = None,
    item_no: str = "1",
    locator: str = "item:1",
    page_no: int | None = 1,
    usability_level: str = "verifiable",
    analysis_usability: str | None = None,
    analysis_status: str = "ready",
    dispute_state: str = "none",
    is_active: bool = True,
    novel_vs_sibling: bool = True,
    question_id: int | None = None,
    create_tier1: bool = True,
    official_answer: str | None = "A",
    answer_origin: str = "official_key",
    shared_context: str | None = None,
    options_json: list[str] | None = None,
) -> tuple[QuestionSource, QuestionAnalysis | None]:
    rev = f"rev-{material_id}-{locator}-{item_no}"
    src = QuestionSource(
        user_id=user_id,
        source_kind=source_kind,
        source_id=material_id,
        chapter_id=chapter_id,
        source_revision=f"srev-{material_id}",
        locator=locator,
        part_path="",
        item_no=item_no,
        item_revision=rev,
        shared_context=shared_context,
        stem=stem,
        options_json=options_json,
        official_answer=official_answer,
        answer_origin=answer_origin,
        page_no=page_no,
        line_no=int(page_no or 1),
        question_id=question_id,
        is_active=is_active,
        usability_level=usability_level,
        dispute_state=dispute_state,
    )
    db.add(src)
    await db.flush()

    ana: QuestionAnalysis | None = None
    if create_tier1:
        ana = QuestionAnalysis(
            user_id=user_id,
            question_source_id=int(src.id),
            item_revision=rev,
            tier="tier1_scan",
            analyzer_version="v1",
            status=analysis_status,
            usability_level=analysis_usability or usability_level,
            capability_tag=capability_tag,
            structural_signature=structural_signature,
            novel_vs_sibling=novel_vs_sibling,
            payload_json={"key_condition": key_condition},
            model_name="test-tier1",
        )
        db.add(ana)
        await db.flush()
    return src, ana


def test_extract_exam_year_and_normalize_stem_fingerprint():
    assert extract_exam_year("概率论 / 历年真题 / 2022年考研真题.pdf") == 2022
    assert extract_exam_year("2015-2024真题合集 / 2019真题.pdf") == 2019
    assert extract_exam_year("高数 / 2021 / 期末试卷.pdf") == 2021
    assert extract_exam_year("线性代数 / 2023-2024学年期末考试.pdf") == 2024
    assert extract_exam_year("2024年数学二真题.pdf") == 2024
    assert extract_exam_year("2024真题.pdf") == 2024
    assert extract_exam_year("2023-2024学年期末卷.pdf") == 2024
    assert extract_exam_year("2022_exam.pdf") == 2022
    assert extract_exam_year("真题 / 2021 / 卷一.pdf") == 2021
    assert extract_exam_year("2026张宇1000题.pdf") == 2026
    assert extract_exam_year("冲刺2024年真题.pdf") == 2024
    assert extract_exam_year("2022Math.pdf") == 2022
    assert extract_exam_year("2015-2024真题合集 / 未标年份卷.pdf") is None
    assert extract_exam_year("第1800题解析.pdf") is None

    # Quantity/unit suffixes and item prefixes without explicit year words MUST NOT be parsed as years.
    assert extract_exam_year("小学数学2000题.pdf") is None
    assert extract_exam_year("英语必背2000词.pdf") is None
    assert extract_exam_year("第2010题练习.pdf") is None
    assert extract_exam_year("三年级上册第3单元课后习题.pdf") is None
    assert extract_exam_year("2024页讲义.pdf") is None
    assert extract_exam_year("计算2000道.pdf") is None
    assert extract_exam_year("作文2000字.pdf") is None
    assert extract_exam_year("单词2000个.pdf") is None
    assert extract_exam_year("高频2000.pdf") is None
    assert extract_exam_year("精选2000.pdf") is None
    assert extract_exam_year("Q2010.pdf") is None
    assert extract_exam_year("No. 2010 练习.pdf") is None
    assert extract_exam_year("#2010.pdf") is None
    assert extract_exam_year("math_2000_questions.pdf") is None
    assert extract_exam_year("vocab 2000 words.pdf") is None
    assert extract_exam_year("长跑2000m.pdf") is None
    assert extract_exam_year("banner_2000px.png") is None
    assert extract_exam_year("第2000-2001题.pdf") is None
    assert extract_exam_year("2050模拟题.pdf") is None

    # Renumbering, punctuation, score tags, and whitespace collapse to the exact same fingerprint.
    fp_a = normalize_stem_fingerprint("2. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，求第二次为红球的概率？(10分)")
    fp_b = normalize_stem_fingerprint("第5题：袋中有3个红球和2个蓝球,不放回连续取两球,求第二次为红球的概率?")
    assert fp_a == fp_b

    # Mathematical comparison operators remain distinct while equivalent Unicode/ASCII match.
    fp_neq_ascii = normalize_stem_fingerprint("设 g'(x) != 0，求证极限存在")
    fp_neq_unicode = normalize_stem_fingerprint("1. 设 g′(x) ≠ 0, 求证极限存在。")
    fp_eq = normalize_stem_fingerprint("设 g'(x) = 0，求证极限存在")
    assert fp_neq_ascii == fp_neq_unicode
    assert fp_neq_ascii != fp_eq


def test_classify_question_relation_all_five_classes_and_condition_flips():
    base_prob = {
        "stem": "2. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
        "capability_tag": "条件概率",
        "structural_signature": "不放回连续两次抽球已知首次结果求第二次概率",
    }
    renumbered = {
        "stem": "5、袋中有3个红球和2个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率?",
        "capability_tag": "条件概率",
        "structural_signature": "不放回连续两次抽球已知首次结果求第二次概率",
    }
    numeric_sib = {
        "stem": "3. 袋中有 6 个红球和 4 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
        "capability_tag": "条件概率",
        "structural_signature": "不放回连续两次抽球已知首次结果求第二次概率",
    }
    diff_method = {
        "stem": "已知两个箱子含不同比例次品，先随机选箱再抽取产品，已知抽到次品，求来自甲箱的后验概率。",
        "capability_tag": "条件概率",
        "structural_signature": "多源混合场景下贝叶斯逆概率计算",
    }
    diff_cap = {
        "stem": "设 f(x) 在闭区间 [a,b] 上连续，在开区间 (a,b) 内可导，求证存在 ξ 满足中值公式。",
        "capability_tag": "中值定理",
        "structural_signature": "闭区间连续开区间可导求导数中值",
    }

    assert classify_question_relation(base_prob, renumbered) == "reprint_duplicate"
    assert classify_question_relation(base_prob, numeric_sib) == "numeric_sibling"
    assert classify_question_relation(base_prob, diff_method) == "same_capability_diff_method"
    assert classify_question_relation(base_prob, diff_cap) == "different_capability"

    # Comprehensive condition polarity / regime contrasts MUST all return distinct_condition_flip!
    flip_pairs = [
        (
            {"stem": "袋中有3红2蓝，有放回连续取两球，求第二次为红球的概率", "capability_tag": "条件概率", "structural_signature": "两步抽球"},
            {"stem": "袋中有3红2蓝，不放回连续取两球，求第二次为红球的概率", "capability_tag": "条件概率", "structural_signature": "两步抽球"},
        ),
        (
            {"stem": "设 f(x) 在闭区间 [a,b] 上连续，在开区间 (a,b) 内可导，求证存在中值点", "capability_tag": "中值定理", "structural_signature": "中值存在性"},
            {"stem": "设 f(x) 在开区间 (a,b) 内连续且可导，不要求端点连续，中值结论是否成立", "capability_tag": "中值定理", "structural_signature": "中值存在性"},
        ),
        (
            {"stem": "不放回连续取两球，已知第一次为红球，求第二次为红球的概率", "capability_tag": "条件概率", "structural_signature": "两步抽球"},
            {"stem": "不放回连续取两球，第一次抽完不看颜色，求第二次为红球的概率", "capability_tag": "条件概率", "structural_signature": "两步抽球"},
        ),
        (
            {"stem": "系统采用非抢占式优先级调度算法，计算平均周转时间", "capability_tag": "CPU调度", "structural_signature": "优先级调度"},
            {"stem": "系统采用抢占式优先级调度算法，计算平均周转时间", "capability_tag": "CPU调度", "structural_signature": "优先级调度"},
        ),
        (
            {"stem": "从 1 到 9 中任选 4 个数字构成密码，允许重复，共有多少种？", "capability_tag": "排列组合", "structural_signature": "计数"},
            {"stem": "从 1 到 9 中任选 4 个数字构成密码，不允许重复，共有多少种？", "capability_tag": "排列组合", "structural_signature": "计数"},
        ),
        (
            {"stem": "已知函数 f(x) 在区间上单调递增，求参数取值范围", "capability_tag": "函数单调性", "structural_signature": "单调性求参"},
            {"stem": "已知函数 f(x) 在区间上单调递减，求参数取值范围", "capability_tag": "函数单调性", "structural_signature": "单调性求参"},
        ),
        (
            {"stem": "判断无穷级数在何种 p 值下收敛", "capability_tag": "级数敛散性", "structural_signature": "p级数判别"},
            {"stem": "判断无穷级数在何种 p 值下发散", "capability_tag": "级数敛散性", "structural_signature": "p级数判别"},
        ),
        (
            {"stem": "设 f(x), g(x) 在 [a,b] 连续且在 (a,b) 内 g'(x) != 0", "capability_tag": "柯西中值定理", "structural_signature": "双函数比值中值"},
            {"stem": "设 f(x), g(x) 在 [a,b] 连续但在某点 g'(x) = 0", "capability_tag": "柯西中值定理", "structural_signature": "双函数比值中值"},
        ),
        (
            {"stem": "若二阶导数 f''(x) > 0，判断极值性质", "capability_tag": "极值判定", "structural_signature": "二阶导判别"},
            {"stem": "若二阶导数 f''(x) < 0，判断极值性质", "capability_tag": "极值判定", "structural_signature": "二阶导判别"},
        ),
        (
            {"stem": "在条件 x >= 0 下求目标函数最小值", "capability_tag": "条件最值", "structural_signature": "边界约束"},
            {"stem": "在条件 x < 0 下求目标函数最小值", "capability_tag": "条件最值", "structural_signature": "边界约束"},
        ),
        (
            {"stem": "已知事件 A 与 B 相互独立，求 P(AB)", "capability_tag": "事件概率", "structural_signature": "积事件概率"},
            {"stem": "已知事件 A 与 B 不独立，求 P(AB) 的取值范围", "capability_tag": "事件概率", "structural_signature": "积事件概率"},
        ),
        (
            {"stem": "判断向量组 α1, α2, α3 线性相关时参数 a 的值", "capability_tag": "向量相关性", "structural_signature": "线性相关性"},
            {"stem": "判断向量组 α1, α2, α3 线性无关时参数 a 的值", "capability_tag": "向量相关性", "structural_signature": "线性相关性"},
        ),
        (
            {"stem": "已知函数在 x0 处可微，求线性主部", "capability_tag": "微分性质", "structural_signature": "局部近似"},
            {"stem": "已知函数在 x0 处不可微，举反例说明", "capability_tag": "微分性质", "structural_signature": "局部近似"},
        ),
    ]
    for item_a, item_b in flip_pairs:
        assert classify_question_relation(item_a, item_b) == "distinct_condition_flip", (item_a, item_b)
        assert find_condition_flips(item_a, item_b), (item_a, item_b)


@pytest.mark.asyncio
async def test_b01_ten_years_eight_comparable_six_appeared_and_excluded_listed(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_multi_year.sqlite")
    try:
        folder = "概率论 / 历年真题"
        async with sessions.begin() as db:
            # 10 exam years (2015..2024):
            # - 2015..2020 (6 years): comparable & scanned, contain Pattern A (不放回条件概率) + Pattern B (全概率)
            # - 2021..2022 (2 years): comparable & scanned, contain ONLY Pattern B (全概率)
            # - 2023 (1 year): unscanned (0 Tier 0 sources)
            # - 2024 (1 year): incomplete_scan (Q1 has Tier 1 for Pattern A, Q2 has no Tier 1!)
            mat_ids_by_year: dict[int, int] = {}
            for year in range(2015, 2025):
                mat = Material(
                    user_id=1,
                    title=f"{folder} / {year}年概率论真题.pdf",
                    file_type="pdf",
                    doc_role="exam",
                    doc_role_source="manual",
                    content=f"{year} exam content",
                    content_status="extracted",
                )
                db.add(mat)
                await db.flush()
                mat_ids_by_year[year] = int(mat.id)

            for year in range(2015, 2021):
                await _add_source_with_tier1(
                    db,
                    user_id=1,
                    material_id=mat_ids_by_year[year],
                    stem=f"1. 袋中有 {year - 2012} 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                    capability_tag="条件概率",
                    structural_signature="不放回连续两次抽球已知首次结果求二次概率",
                    key_condition="不放回且已知第一次结果",
                    item_no="1",
                    locator="item:1",
                    page_no=2,
                )
                await _add_source_with_tier1(
                    db,
                    user_id=1,
                    material_id=mat_ids_by_year[year],
                    stem=f"2. 有 {year - 2013} 个箱子按不同次品率供货，求随机抽到次品的概率？",
                    capability_tag="全概率公式",
                    structural_signature="多源划分下求全概率",
                    key_condition="完备事件组划分",
                    item_no="2",
                    locator="item:2",
                    page_no=3,
                )

            for year in (2021, 2022):
                await _add_source_with_tier1(
                    db,
                    user_id=1,
                    material_id=mat_ids_by_year[year],
                    stem=f"1. 工厂有 {year - 2018} 条产线次品率不同，随机抽取一件产品为次品的概率是多少？",
                    capability_tag="全概率公式",
                    structural_signature="多源划分下求全概率",
                    key_condition="完备事件组划分",
                    item_no="1",
                    locator="item:1",
                    page_no=1,
                )

            # 2023: unscanned (no QuestionSource rows).
            # 2024: incomplete_scan (1 ready Tier 1 + 1 missing Tier 1 -> must be excluded!).
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=mat_ids_by_year[2024],
                stem="1. 袋中有 12 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果求二次概率",
                item_no="1",
                locator="item:1",
                page_no=1,
                create_tier1=True,
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=mat_ids_by_year[2024],
                stem="2. 尚未完成 Tier 1 扫描的题干。",
                capability_tag="",
                structural_signature="",
                item_no="2",
                locator="item:2",
                page_no=2,
                create_tier1=False,
            )

        async with sessions() as db:
            result = await build_exam_pattern_map(db, 1, folder_path=folder)
            via_wrapper = await get_folder_exam_pattern_map(db, 1, folder)

        assert result == via_wrapper
        assert result["total_exam_materials"] == 10
        assert result["comparable_exam_materials"] == 8
        assert result["comparable_years"] == [2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022]

        excluded_by_year = {row["year"]: row for row in result["excluded_years"]}
        assert set(excluded_by_year.keys()) == {2023, 2024}
        assert excluded_by_year[2023]["reason"] == "unscanned"
        assert excluded_by_year[2023]["material_id"] == mat_ids_by_year[2023]
        assert excluded_by_year[2024]["reason"] == "incomplete_scan"
        assert excluded_by_year[2024]["material_id"] == mat_ids_by_year[2024]

        by_cap = {p["capability_tag"]: p for p in result["patterns"]}
        pat_cond = by_cap["条件概率"]
        assert pat_cond["appeared_years"] == 6
        assert pat_cond["comparable_years"] == 8
        assert pat_cond["year_coverage_label"] == "6/8 年"
        assert pat_cond["years"] == [2015, 2016, 2017, 2018, 2019, 2020]
        assert pat_cond["exam_count"] == 6
        assert pat_cond["textbook_count"] == 0
        assert pat_cond["wrong_count"] == 0

        pat_total = by_cap["全概率公式"]
        assert pat_total["appeared_years"] == 8
        assert pat_total["comparable_years"] == 8
        assert pat_total["year_coverage_label"] == "8/8 年"
        assert pat_total["exam_count"] == 8

        # Honest limits: no fake exam prediction wording anywhere in response.
        serialized = json.dumps(result, ensure_ascii=False)
        assert "明年必考" not in serialized
        assert "预测明年" not in serialized

        # Also verify needs_check exam material exclusion.
        async with sessions.begin() as db:
            m_nc = Material(
                user_id=1,
                title=f"{folder} / 2014年概率论真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2014 visual exam",
                content_status="extracted",
            )
            db.add(m_nc)
            await db.flush()
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_nc.id),
                stem="1. 如图所示概率密度曲线，求阴影面积。",
                capability_tag="概率密度",
                structural_signature="看图求面积",
                usability_level="needs_check",
                analysis_usability="needs_check",
                analysis_status="needs_check",
                item_no="1",
                locator="item:1",
                page_no=1,
            )

        async with sessions() as db:
            res_nc = await build_exam_pattern_map(db, 1, folder_path=folder)
        excl_nc = {row["year"]: row for row in res_nc["excluded_years"]}
        assert excl_nc[2014]["reason"] == "needs_check"
        assert 2014 not in res_nc["comparable_years"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_duplicate_scan_reimport_and_renumbering_never_inflate_counts(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_dedup.sqlite")
    try:
        folder = "概率论 / 去重验证"
        async with sessions.begin() as db:
            m2022_orig = Material(
                user_id=1,
                title=f"{folder} / 2022年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2022 orig",
                content_status="extracted",
            )
            m2022_rescan = Material(
                user_id=1,
                title=f"{folder} / 2022年真题(扫描复件).pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2022 rescan",
                content_status="extracted",
            )
            m_undated_copy = Material(
                user_id=1,
                title=f"{folder} / 重扫副本真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="undated rescan",
                content_status="extracted",
            )
            m2023_new = Material(
                user_id=1,
                title=f"{folder} / 2023年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2023 exam",
                content_status="extracted",
            )
            db.add_all([m2022_orig, m2022_rescan, m_undated_copy, m2023_new])
            await db.flush()

            # Q2 in 2022 orig
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022_orig.id),
                stem="2. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？(10分)",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球已知首次结果",
                item_no="2",
                locator="item:2",
                page_no=1,
            )
            # Renumbered Q5 duplicate inside the SAME 2022 paper!
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022_orig.id),
                stem="5、袋中有3个红球和2个蓝球,不放回连续取两球,已知第一次为红球,求第二次为红球的概率?",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球已知首次结果",
                item_no="5",
                locator="item:5",
                page_no=2,
            )
            # Duplicate re-import of 2022 paper (different material_id, renumbered Q7)
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022_rescan.id),
                stem="第7题：袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球已知首次结果",
                item_no="7",
                locator="item:7",
                page_no=3,
            )
            # Undated duplicate scan of the exact same question
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_undated_copy.id),
                stem="Q1. 袋中有3个红球和2个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球已知首次结果",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            # Distinct exam year 2023 with numeric sibling -> SHOULD count as year 2 & exam_count 2
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2023_new.id),
                stem="4. 袋中有 5 个红球和 4 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球已知首次结果",
                item_no="4",
                locator="item:4",
                page_no=4,
            )

        async with sessions() as db:
            res = await build_exam_pattern_map(db, 1, folder_path=folder)

        assert res["comparable_years"] == [2022, 2023]
        assert len(res["patterns"]) == 1
        pat = res["patterns"][0]
        # 4 duplicate/renumbered copies of 2022 collapse to 1, plus 1 from 2023 -> exact total 2!
        assert pat["exam_count"] == 2
        assert pat["appeared_years"] == 2
        assert pat["comparable_years"] == 2
        assert pat["year_coverage_label"] == "2/2 年"
        assert pat["years"] == [2022, 2023]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_condition_flip_stems_never_falsely_merge(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_anti_merge.sqlite")
    try:
        folder = "高等数学 / 反误合并测试"
        async with sessions.begin() as db:
            m2021 = Material(
                user_id=1,
                title=f"{folder} / 2021年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2021",
                content_status="extracted",
            )
            m2022 = Material(
                user_id=1,
                title=f"{folder} / 2022年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2022",
                content_status="extracted",
            )
            db.add_all([m2021, m2022])
            await db.flush()

            # Deliberately give IDENTICAL Tier 1 capability_tag and structural_signature to opposite conditions!
            # Pair 1: 有放回 vs 不放回
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2021.id),
                stem="1. 袋中有 3 个红球和 2 个蓝球，有放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="连续两次抽球求第二次概率",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022.id),
                stem="1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="连续两次抽球求第二次概率",
                item_no="1",
                locator="item:1",
                page_no=1,
            )

            # Pair 2: 闭区间连续 vs 开区间连续不要求端点连续
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2021.id),
                stem="2. 设 f(x) 在闭区间 [a,b] 上连续，在开区间 (a,b) 内可导，证明存在 ξ 满足拉格朗日中值定理。",
                capability_tag="中值定理",
                structural_signature="区间连续可导函数中值存在性",
                item_no="2",
                locator="item:2",
                page_no=2,
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022.id),
                stem="2. 设 f(x) 在开区间 (a,b) 内连续且可导，不要求端点连续，拉格朗日中值结论是否仍必然成立？",
                capability_tag="中值定理",
                structural_signature="区间连续可导函数中值存在性",
                item_no="2",
                locator="item:2",
                page_no=2,
            )

        async with sessions() as db:
            res = await build_exam_pattern_map(db, 1, folder_path=folder)

        cond_patterns = [p for p in res["patterns"] if p["capability_tag"] == "条件概率"]
        mvt_patterns = [p for p in res["patterns"] if p["capability_tag"] == "中值定理"]

        # Must stay strictly separated into 2 distinct patterns each (NEVER merged into count 2)!
        assert len(cond_patterns) == 2
        assert all(p["exam_count"] == 1 and p["appeared_years"] == 1 for p in cond_patterns)
        assert all("有放回 vs 不放回" in p["typical_condition_flip"] for p in cond_patterns)

        assert len(mvt_patterns) == 2
        assert all(p["exam_count"] == 1 and p["appeared_years"] == 1 for p in mvt_patterns)
        assert all("闭区间连续" in p["typical_condition_flip"] for p in mvt_patterns)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_three_separate_columns_retracted_wrong_and_exact_traceability(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_columns_trace.sqlite")
    try:
        folder = "概率论 / 综合专题"
        async with sessions.begin() as db:
            exam_2022 = Material(
                user_id=1,
                title=f"{folder} / 2022年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="exam 2022",
                content_status="extracted",
            )
            exam_2023 = Material(
                user_id=1,
                title=f"{folder} / 2023年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="exam 2023",
                content_status="extracted",
            )
            textbook = Material(
                user_id=1,
                title=f"{folder} / 概率论教材.md",
                file_type="md",
                doc_role="textbook",
                doc_role_source="manual",
                content="textbook",
                content_status="extracted",
            )
            db.add_all([exam_2022, exam_2023, textbook])
            await db.flush()

            ch = Chapter(material_id=int(textbook.id), title="第3章 条件概率", order_index=1, content="...")
            db.add(ch)
            await db.flush()

            # Create Questions + WrongQuestions (1 active, 1 retracted) + QuizRecord for steady pattern.
            q_wrong_active = Question(
                user_id=1,
                chapter_id=int(ch.id),
                question_type="short_answer",
                content="袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                answer="1/2",
            )
            q_wrong_retracted = Question(
                user_id=1,
                chapter_id=int(ch.id),
                question_type="short_answer",
                content="袋中有 5 个红球和 3 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                answer="4/7",
            )
            q_steady = Question(
                user_id=1,
                chapter_id=int(ch.id),
                question_type="short_answer",
                content="三条产线次品率不同，随机抽检求次品总概率。",
                answer="0.03",
            )
            db.add_all([q_wrong_active, q_wrong_retracted, q_steady])
            await db.flush()

            db.add_all([
                WrongQuestion(
                    user_id=1,
                    question_id=int(q_wrong_active.id),
                    wrong_count=2,
                    mastery_status="not_mastered",
                    knowledge_point="条件概率",
                    retracted_at=None,
                ),
                WrongQuestion(
                    user_id=1,
                    question_id=int(q_wrong_retracted.id),
                    wrong_count=1,
                    mastery_status="not_mastered",
                    knowledge_point="条件概率",
                    retracted_at=NOW,  # Retracted -> MUST NOT count!
                ),
                QuizRecord(
                    question_id=int(q_steady.id),
                    user_answer="0.03",
                    is_correct=True,
                    time_spent=45,
                    created_at=NOW,
                ),
            ])
            await db.flush()

            # Pattern 1 ("条件概率"): 2 exam items + 2 distinct textbook items (plus 1 chapter duplicate of textbook item) + 1 active wrong!
            s_ex1, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(exam_2022.id),
                stem="1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果",
                item_no="1",
                locator="item:1",
                page_no=5,
                question_id=int(q_wrong_active.id),
            )
            s_ex2, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(exam_2023.id),
                stem="3. 袋中有 5 个红球和 3 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果",
                item_no="3",
                locator="item:3",
                page_no=7,
                question_id=int(q_wrong_retracted.id),
            )
            # Textbook item 1 (identical stem to exam_2022 Q1 -> counts separately in textbook_count!)
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(textbook.id),
                chapter_id=int(ch.id),
                source_kind="chapter",
                stem="例1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果",
                item_no="例1",
                locator="ch:1",
                page_no=42,
            )
            # Duplicate of textbook item 1 synced at textbook level -> deduplicated!
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(textbook.id),
                source_kind="textbook",
                stem="1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果",
                item_no="1",
                locator="tb:1",
                page_no=42,
            )
            # Textbook item 2 (distinct numeric sibling)
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(textbook.id),
                chapter_id=int(ch.id),
                source_kind="chapter",
                stem="2. 袋中有 7 个红球和 4 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续两次抽球已知首次结果",
                item_no="2",
                locator="ch:2",
                page_no=43,
            )

            # Pattern 2 ("全概率公式"): 1 exam item + 0 textbook + 0 wrong + correct QuizRecord -> steady!
            s_steady, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(exam_2022.id),
                stem="2. 三条产线次品率不同，随机抽检求次品总概率。",
                capability_tag="全概率公式",
                structural_signature="完备划分全概率求值",
                item_no="2",
                locator="item:2",
                page_no=6,
                question_id=int(q_steady.id),
            )
            # Pattern 3 ("独立性"): 1 exam item, no quiz records, no wrong -> unpracticed!
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(exam_2023.id),
                stem="4. 证明事件 A 与 B 相互独立时其补事件也相互独立。",
                capability_tag="事件独立性",
                structural_signature="独立事件补集性质证明",
                item_no="4",
                locator="item:4",
                page_no=8,
            )
            expected_ids = {int(s_ex1.id), int(s_ex2.id)}
            steady_src_id = int(s_steady.id)
            exam_2022_id = int(exam_2022.id)
            exam_2023_id = int(exam_2023.id)

        async with sessions() as db:
            res = await build_exam_pattern_map(db, 1, folder_path=folder)

        by_cap = {p["capability_tag"]: p for p in res["patterns"]}

        cond = by_cap["条件概率"]
        assert cond["exam_count"] == 2
        assert cond["textbook_count"] == 2
        assert cond["wrong_count"] == 1  # Retracted wrong question excluded!
        assert cond["personal_status"] == "needs_attention"
        assert cond["appeared_years"] == 2
        assert cond["year_coverage_label"] == "2/2 年"

        # Exact provenance traceability back to QuestionSource / Material / page_no.
        reps_by_id = {r["question_source_id"]: r for r in cond["representative_sources"]}
        assert expected_ids.issubset(set(reps_by_id.keys()))
        assert reps_by_id[int(s_ex1.id)]["material_id"] == exam_2022_id
        assert reps_by_id[int(s_ex1.id)]["year"] == 2022
        assert reps_by_id[int(s_ex1.id)]["page_no"] == 5
        assert reps_by_id[int(s_ex1.id)]["locator"] == "item:1"
        assert reps_by_id[int(s_ex2.id)]["material_id"] == exam_2023_id
        assert reps_by_id[int(s_ex2.id)]["page_no"] == 7

        total_p = by_cap["全概率公式"]
        assert total_p["exam_count"] == 1
        assert total_p["textbook_count"] == 0
        assert total_p["wrong_count"] == 0
        assert total_p["personal_status"] == "steady"
        assert total_p["representative_sources"][0]["question_source_id"] == steady_src_id
        assert total_p["representative_sources"][0]["page_no"] == 6

        indep = by_cap["事件独立性"]
        assert indep["personal_status"] == "unpracticed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_zero_leak_foreign_user_reserved_disputed_and_inactive(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_isolation.sqlite")
    try:
        folder = "概率论 / 隐私隔离"
        async with sessions.begin() as db:
            # User 1 normal exam paper (2022) containing:
            # - 1 normal active verified source
            # - 1 reserved source (with secret marker + linked WrongQuestion)
            # - 1 analysis-level reserved source
            # - 1 disputed source
            # - 1 inactive source
            u1_exam = Material(
                user_id=1,
                title=f"{folder} / 2022年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="u1 2022",
                content_status="extracted",
            )
            # User 1 pure reserved holdout paper (2025) -> MUST leave zero trace!
            u1_holdout = Material(
                user_id=1,
                title=f"{folder} / 2025年保密后测卷.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="u1 reserved holdout",
                content_status="extracted",
            )
            # User 2 foreign exam paper in the EXACT same folder path -> MUST leave zero trace!
            u2_exam = Material(
                user_id=2,
                title=f"{folder} / 2020年外部用户真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="u2 2020",
                content_status="extracted",
            )
            db.add_all([u1_exam, u1_holdout, u2_exam])
            await db.flush()

            ch1 = Chapter(material_id=int(u1_exam.id), title="卷1", order_index=1, content="...")
            ch2 = Chapter(material_id=int(u2_exam.id), title="卷2", order_index=1, content="...")
            db.add_all([ch1, ch2])
            await db.flush()

            q_u1_reserved = Question(
                user_id=1,
                chapter_id=int(ch1.id),
                question_type="short_answer",
                content="SECRET_RESERVED_TOKEN_999 保留题干",
                answer="42",
            )
            q_u2_foreign = Question(
                user_id=2,
                chapter_id=int(ch2.id),
                question_type="short_answer",
                content="FOREIGN_USER_SECRET_888 袋中有 3 个红球和 2 个蓝球，不放回连续取两球",
                answer="1/2",
            )
            db.add_all([q_u1_reserved, q_u2_foreign])
            await db.flush()

            db.add_all([
                WrongQuestion(
                    user_id=1,
                    question_id=int(q_u1_reserved.id),
                    wrong_count=3,
                    mastery_status="not_mastered",
                    knowledge_point="条件概率",
                ),
                WrongQuestion(
                    user_id=2,
                    question_id=int(q_u2_foreign.id),
                    wrong_count=5,
                    mastery_status="not_mastered",
                    knowledge_point="条件概率",
                ),
            ])
            await db.flush()

            # 1 normal verified source
            normal_src, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_exam.id),
                stem="1. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，已知第一次为红球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            # 2 reserved source in same exam
            reserved_src, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_exam.id),
                stem="2. SECRET_RESERVED_TOKEN_999 袋中有 9 个红球和 2 个蓝球，不放回连续取两球。",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球",
                usability_level="reserved",
                analysis_usability="reserved",
                question_id=int(q_u1_reserved.id),
                item_no="2",
                locator="item:2",
                page_no=2,
            )
            # 3 analysis-level reserved source
            ana_reserved_src, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_exam.id),
                stem="3. SECRET_ANALYSIS_RESERVED_777 保留分析题。",
                capability_tag="全概率公式",
                structural_signature="多源划分",
                usability_level="verifiable",
                analysis_usability="reserved",
                item_no="3",
                locator="item:3",
                page_no=3,
            )
            # 4 disputed source
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_exam.id),
                stem="4. 有争议的题目，袋中有 8 个红球和 2 个蓝球，不放回连续取两球。",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球",
                dispute_state="disputed",
                analysis_status="disputed",
                item_no="4",
                locator="item:4",
                page_no=4,
            )
            # 5 inactive source
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_exam.id),
                stem="5. 旧版本已停用题目，袋中有 7 个红球和 2 个蓝球，不放回连续取两球。",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球",
                is_active=False,
                item_no="5",
                locator="item:5",
                page_no=5,
            )
            # 6 pure reserved holdout paper
            holdout_src, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(u1_holdout.id),
                stem="1. HOLDOUT_SECRET_2025 保留后测专卷题目。",
                capability_tag="贝叶斯定理",
                structural_signature="后验逆概率",
                usability_level="reserved",
                analysis_usability="reserved",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            # 7 foreign user source
            await _add_source_with_tier1(
                db,
                user_id=2,
                material_id=int(u2_exam.id),
                stem="1. FOREIGN_USER_SECRET_888 袋中有 3 个红球和 2 个蓝球，不放回连续取两球。",
                capability_tag="条件概率",
                structural_signature="不放回连续抽球",
                item_no="1",
                locator="item:1",
                page_no=1,
                question_id=int(q_u2_foreign.id),
            )
            forbidden_source_ids = {int(reserved_src.id), int(ana_reserved_src.id), int(holdout_src.id)}

        async with sessions() as db:
            res = await build_exam_pattern_map(db, 1, folder_path=folder)
            interleave = await plan_pattern_interleaving_practice(db, 1, folder_path=folder, user_requested=True)

        blob = json.dumps({"map": res, "interleave": interleave}, ensure_ascii=False)
        for secret in (
            "SECRET_RESERVED_TOKEN_999",
            "SECRET_ANALYSIS_RESERVED_777",
            "HOLDOUT_SECRET_2025",
            "保密后测卷",
            "FOREIGN_USER_SECRET_888",
            "外部用户真题",
            "贝叶斯定理",
            "reserved",
        ):
            assert secret not in blob, f"Leaked secret token: {secret}"

        assert res["total_exam_materials"] == 1
        assert res["comparable_exam_materials"] == 1
        assert res["comparable_years"] == [2022]
        assert res["excluded_years"] == []
        assert len(res["patterns"]) == 1

        pat = res["patterns"][0]
        assert pat["exam_count"] == 1
        assert pat["wrong_count"] == 0
        assert [r["question_source_id"] for r in pat["representative_sources"]] == [int(normal_src.id)]
        assert not (forbidden_source_ids & {r["question_source_id"] for r in pat["representative_sources"]})

        # Disputed & inactive excluded cleanly without leaking reserved counts.
        assert res["excluded_counts"]["disputed_sources"] == 1
        assert res["excluded_counts"]["inactive_sources"] == 1
        assert "reserved" not in json.dumps(res["excluded_counts"]).lower()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_interleaving_discrimination_hides_method_names_and_respects_foundation(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_interleaving.sqlite")
    try:
        folder = "微积分 / 中值定理真题"
        other_folder = "操作系统 / 调度真题"
        async with sessions.begin() as db:
            m_calc = Material(
                user_id=1,
                title=f"{folder} / 2023年微积分真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="calc 2023",
                content_status="extracted",
            )
            m_os = Material(
                user_id=1,
                title=f"{other_folder} / 2023年操作系统真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="os 2023",
                content_status="extracted",
            )
            db.add_all([m_calc, m_os])
            await db.flush()

            ch_calc = Chapter(material_id=int(m_calc.id), title="中值定理", order_index=1, content="...")
            db.add(ch_calc)
            await db.flush()

            q_lagrange = Question(
                user_id=1,
                chapter_id=int(ch_calc.id),
                question_type="short_answer",
                content="用拉格朗日中值定理证明闭区间上单函数差值存在中值点。",
                answer="ok",
            )
            q_cauchy = Question(
                user_id=1,
                chapter_id=int(ch_calc.id),
                question_type="short_answer",
                content="用柯西中值定理处理双函数比值且 g'(x) != 0 的证明题。",
                answer="ok",
            )
            db.add_all([q_lagrange, q_cauchy])
            await db.flush()

            s_lag, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_calc.id),
                stem="1. 已知单函数 f(x) 在闭区间 [a,b] 连续，请用拉格朗日中值定理证明差商等于某点导数。",
                capability_tag="拉格朗日中值定理",
                structural_signature="单函数闭区间连续开区间可导差商中值",
                key_condition="闭区间连续且单函数",
                item_no="1",
                locator="item:1",
                page_no=3,
                question_id=int(q_lagrange.id),
            )
            s_cau, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_calc.id),
                stem="2. 已知双函数 f(x), g(x) 在闭区间 [a,b] 连续且 g'(x) != 0，请用柯西中值定理证明比值等式。",
                capability_tag="柯西中值定理",
                structural_signature="双函数闭区间连续且分母导数不为0比值中值",
                key_condition="双函数且 g'(x) != 0",
                item_no="2",
                locator="item:2",
                page_no=4,
                question_id=int(q_cauchy.id),
            )
            # Also add a reserved source in same exam to guarantee it never enters interleaving!
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_calc.id),
                stem="3. INTERLEAVE_RESERVED_SECRET_555 罗尔中值定理保留题。",
                capability_tag="罗尔中值定理",
                structural_signature="端点相等中值",
                usability_level="reserved",
                analysis_usability="reserved",
                item_no="3",
                locator="item:3",
                page_no=5,
            )
            # Unrelated subject material for cross-subject jump guard check.
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_os.id),
                stem="1. 给定进程到达与运行时间，按非抢占式短作业优先计算周转时间。",
                capability_tag="短作业优先调度",
                structural_signature="非抢占式CPU调度周转时间",
                item_no="1",
                locator="item:1",
                page_no=1,
            )

            lag_id, cau_id = int(s_lag.id), int(s_cau.id)
            q_lag_id, q_cau_id = int(q_lagrange.id), int(q_cauchy.id)

        # 1. Before any mastery (beginner, user_requested=False) -> separate worked examples first!
        async with sessions() as db:
            pmap = await build_exam_pattern_map(db, 1, folder_path=folder)
            assert pmap["interleaving_available"] is True

            beginner_plan = await plan_pattern_interleaving_practice(
                db,
                1,
                folder_path=folder,
                user_requested=False,
            )
            assert beginner_plan["mode"] == "separate_worked_examples"
            assert beginner_plan["interleaving_allowed"] is False
            assert beginner_plan["prompts"] == []
            assert len(beginner_plan["worked_examples"]) == 2
            assert "INTERLEAVE_RESERVED_SECRET_555" not in json.dumps(beginner_plan, ensure_ascii=False)

            # 2. Explicit user request for mixed confusable practice -> interleaved with method names hidden!
            requested_plan = await plan_pattern_interleaving_practice(
                db,
                1,
                folder_path=folder,
                user_requested=True,
            )
            assert requested_plan["mode"] == "interleaved_discrimination"
            assert requested_plan["interleaving_allowed"] is True
            assert requested_plan["hide_method_names"] is True
            assert requested_plan["grants_mastery"] is False
            assert len(requested_plan["prompts"]) == 2
            returned_source_ids = {p["question_source_id"] for p in requested_plan["prompts"]}
            assert returned_source_ids == {lag_id, cau_id}

            for prompt in requested_plan["prompts"]:
                vis = prompt["visible_prompt"]
                assert vis["method_name_hidden"] is True
                assert vis["answer_category_disclosed"] is False
                vis_blob = json.dumps(vis, ensure_ascii=False)
                # Method/pattern names MUST be stripped from learner-facing prompt!
                assert "拉格朗日中值定理" not in vis_blob
                assert "柯西中值定理" not in vis_blob
                assert "INTERLEAVE_RESERVED_SECRET_555" not in vis_blob
                assert "expected_pattern_key" not in vis
                # Problem conditions (like 闭区间 / g'(x) != 0) MUST remain intact so learner can discriminate!
                assert "闭区间" in vis["prompt_text"]
                assert vis["question_source_id"] in {lag_id, cau_id}
                assert vis["page_no"] in {3, 4}

        # 3. Grant preliminary mastery via QuizRecords -> automatic interleaving unlocks without user_requested!
        async with sessions.begin() as db:
            db.add_all([
                QuizRecord(question_id=q_lag_id, user_answer="ok", is_correct=True, time_spent=30, created_at=NOW),
                QuizRecord(question_id=q_cau_id, user_answer="ok", is_correct=True, time_spent=35, created_at=NOW),
            ])

        async with sessions() as db:
            mastered_plan = await plan_pattern_interleaving_practice(
                db,
                1,
                folder_path=folder,
                user_requested=False,
            )
            assert mastered_plan["mode"] == "interleaved_discrimination"
            assert mastered_plan["interleaving_allowed"] is True
            assert mastered_plan["hide_method_names"] is True
            assert len(mastered_plan["prompts"]) == 2

            # 4. Blocking unrelated subjects when same_dimension=False or cross-folder explicit mix!
            blocked = await plan_pattern_interleaving_practice(
                db,
                1,
                folder_path=folder,
                same_dimension=False,
                user_requested=True,
            )
            assert blocked["mode"] == "blocked_unrelated_subjects"
            assert blocked["interleaving_allowed"] is False
            assert blocked["random_subject_jump_blocked"] is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_b01_edge_cases_partial_pdf_stale_revision_answer_key_and_polarity_safe_wrong_link(tmp_path):
    engine, sessions = await _make_db(tmp_path, "b01_edges.sqlite")
    try:
        folder = "概率论 / 边界回归"
        async with sessions.begin() as db:
            m2021_ok = Material(
                user_id=1,
                title=f"{folder} / 2021年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2021 ok",
                content_status="extracted",
            )
            m2021_ans_key = Material(
                user_id=1,
                title=f"{folder} / 2021年真题参考答案.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="1. A",
                content_status="extracted",
            )
            m2022_partial = Material(
                user_id=1,
                title=f"{folder} / 2022年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2022 partial",
                content_status="partial",
            )
            m2023_stale = Material(
                user_id=1,
                title=f"{folder} / 2023年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="2023 stale",
                content_status="extracted",
            )
            m_os_other = Material(
                user_id=1,
                title="操作系统 / 2021年真题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="os 2021",
                content_status="extracted",
            )
            db.add_all([m2021_ok, m2021_ans_key, m2022_partial, m2023_stale, m_os_other])
            await db.flush()

            ch_prob = Chapter(material_id=int(m2021_ok.id), title="条件概率", order_index=1, content="...")
            db.add(ch_prob)
            await db.flush()

            # 2021 paper has BOTH 有放回 and 不放回 sources (no question_id FK!) and references companion answer key.
            s_with, _ = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2021_ok.id),
                stem="1. 袋中有 3 个红球和 2 个蓝球，有放回连续取两球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="两步抽球条件概率",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            s_with.answer_source_ref = {"material_id": int(m2021_ans_key.id), "title": m2021_ans_key.title}
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2021_ok.id),
                stem="2. 袋中有 3 个红球和 2 个蓝球，不放回连续取两球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="两步抽球条件概率",
                item_no="2",
                locator="item:2",
                page_no=2,
            )
            # 2022 partial extraction -> MUST be excluded as incomplete_scan even though its 1 extracted source has Tier 1.
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2022_partial.id),
                stem="1. 袋中有 4 个红球和 2 个蓝球，不放回连续取两球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="两步抽球条件概率",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            # 2023 source whose Tier 1 analysis has an outdated item_revision -> MUST be unscanned!
            s_stale, ana_stale = await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m2023_stale.id),
                stem="1. 袋中有 6 个红球和 2 个蓝球，不放回连续取两球，求第二次为红球的概率？",
                capability_tag="条件概率",
                structural_signature="两步抽球条件概率",
                item_no="1",
                locator="item:1",
                page_no=1,
            )
            assert ana_stale is not None
            s_stale.item_revision = "rev-updated-v2"

            # OS exam in another root folder (1 pattern) to test cross-subject blocking.
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_os_other.id),
                stem="1. 给定进程列表，用非抢占式短作业优先计算周转时间。",
                capability_tag="短作业优先",
                structural_signature="非抢占调度",
                item_no="1",
                locator="item:1",
                page_no=1,
            )

            # WrongQuestion without question_id FK, matching ONLY 有放回 (MUST NOT leak into 不放回!).
            q_with = Question(
                user_id=1,
                chapter_id=int(ch_prob.id),
                question_type="short_answer",
                content="袋中有 5 个红球和 3 个蓝球，有放回连续取两球，求第二次为红球的概率？",
                answer="5/8",
            )
            db.add(q_with)
            await db.flush()
            db.add(
                WrongQuestion(
                    user_id=1,
                    question_id=int(q_with.id),
                    wrong_count=1,
                    mastery_status="not_mastered",
                    knowledge_point="条件概率",
                )
            )
            m2021_id, m_os_id = int(m2021_ok.id), int(m_os_other.id)

        async with sessions() as db:
            # 1. Empty material_ids returns empty map without falling back to all materials.
            empty_res = await build_exam_pattern_map(db, 1, material_ids=[])
            assert empty_res["patterns"] == []
            assert empty_res["total_exam_materials"] == 0
            assert empty_res["interleaving_available"] is False

            # 2. Folder scope: companion answer key is NOT listed in excluded_years; partial=incomplete_scan; stale=unscanned!
            res = await build_exam_pattern_map(db, 1, folder_path=folder)
            assert res["total_exam_materials"] == 3
            assert res["comparable_exam_materials"] == 1
            assert res["comparable_years"] == [2021]
            excl = {row["year"]: row["reason"] for row in res["excluded_years"]}
            assert excl == {2022: "incomplete_scan", 2023: "unscanned"}

            # 3. WrongQuestion attached ONLY to 有放回 pattern, NOT 不放回!
            assert len(res["patterns"]) == 2
            with_pat = next(p for p in res["patterns"] if "有放回" in p["representative_sources"][0]["stem_preview"])
            without_pat = next(p for p in res["patterns"] if "不放回" in p["representative_sources"][0]["stem_preview"])
            assert with_pat["wrong_count"] == 1
            assert with_pat["personal_status"] == "needs_attention"
            assert without_pat["wrong_count"] == 0
            assert without_pat["personal_status"] == "unpracticed"

            # 4. Cross-root-folder explicit mix (1 probability pattern vs 1 OS pattern) MUST be blocked!
            cross_blocked = await plan_pattern_interleaving_practice(
                db,
                1,
                material_ids=[m2021_id, m_os_id],
                pattern_keys=[with_pat["pattern_key"], (await build_exam_pattern_map(db, 1, material_ids=[m_os_id]))["patterns"][0]["pattern_key"]],
                user_requested=True,
            )
            assert cross_blocked["mode"] == "blocked_unrelated_subjects"
            assert cross_blocked["interleaving_allowed"] is False
            assert cross_blocked["random_subject_jump_blocked"] is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_undated_elementary_and_textbook_collection_universal_mode(tmp_path):
    engine, sessions = await _make_db(tmp_path, "undated_universal.db")
    try:
        folder = "小学三年级数学"
        async with sessions.begin() as db:
            m_workbook = Material(
                user_id=1,
                title=f"{folder} / 小学数学2000题.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="1. 鸡兔同笼练习\n2. 植树问题两端都栽",
                content_status="extracted",
            )
            m_vocab = Material(
                user_id=1,
                title=f"{folder} / 英语必背2000词.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="1. 词义辨析",
                content_status="extracted",
            )
            m_item_no = Material(
                user_id=1,
                title=f"{folder} / 第2010题练习.pdf",
                file_type="pdf",
                doc_role="exam",
                doc_role_source="manual",
                content="1. 两位数乘法竖式",
                content_status="extracted",
            )
            m_textbook = Material(
                user_id=1,
                title=f"{folder} / 三年级上册第3单元课后习题.pdf",
                file_type="pdf",
                doc_role="textbook",
                doc_role_source="manual",
                content="1. 植树问题两端都栽课后练习",
                content_status="extracted",
            )
            db.add_all([m_workbook, m_vocab, m_item_no, m_textbook])
            await db.flush()

            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_workbook.id),
                stem="1. 在一条长 100 米的小路一侧植树，每隔 5 米栽一棵，两端都栽，一共要栽多少棵？",
                capability_tag="植树问题",
                structural_signature="直线路段等距植树两端都栽求棵数",
                source_kind="exam",
                item_no="1",
                locator="item:1",
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_textbook.id),
                stem="2. 操场跑道长 80 米，每隔 4 米插一面彩旗，两端都插，一共插多少面？",
                capability_tag="植树问题",
                structural_signature="直线路段等距植树两端都栽求棵数",
                source_kind="textbook",
                item_no="2",
                locator="item:2",
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_item_no.id),
                stem="1. 列竖式计算 24 × 13。",
                capability_tag="两位数乘法",
                structural_signature="两位数乘两位数竖式计算",
                source_kind="exam",
                item_no="1",
                locator="item:1",
            )
            await _add_source_with_tier1(
                db,
                user_id=1,
                material_id=int(m_vocab.id),
                stem="1. 根据句意选择合适动词填空。",
                capability_tag="基础词汇辨析",
                structural_signature="语境动词词义辨析",
                source_kind="exam",
                item_no="1",
                locator="item:1",
            )

        async with sessions() as db:
            res = await build_exam_pattern_map(db, 1, folder_path=folder)
            assert res["comparable_years"] == []
            assert res["has_year_dimension"] is False
            assert res["collection_mode"] == "practice_collection"
            assert res["total_practice_materials"] == 4
            assert len(res["patterns"]) == 3

            serialized = json.dumps(res, ensure_ascii=False)
            assert "暂无可比年份" not in serialized

            for pat in res["patterns"]:
                assert pat["year_coverage_label"] == ""
                assert pat["comparable_years"] == 0
                assert pat["years"] == []

            tree_pat = next(p for p in res["patterns"] if p["capability_tag"] == "植树问题")
            assert tree_pat["exam_count"] == 1
            assert tree_pat["textbook_count"] == 1
    finally:
        await engine.dispose()
