"""Tests for the 2-layer progressive distillation-first reading policy."""
from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.database as dbmod
import app.models  # noqa: F401
from app.ai.turn_runtime import _digest_result
from app.database import Base, _configure_sqlite_connection
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.routers.materials import get_material_distillation_overview
from app.services.material_distillation_service import (
    BOOK_SYSTEM_PROMPT,
    CHAPTER_SYSTEM_PROMPT,
    BookDistillationOutput,
    ChapterDistillationOutput,
    DifficultyProfile,
    DocumentDistillationOutput,
    EXTRACTOR_VERSION,
    _merge_book_skeletons_deterministically,
    build_distilled_knowledge_index_hint,
    execute_read_distilled_knowledge_tool,
    format_chapter_distillation_for_prompt,
    verify_chapter_distillation,
)
from app.services.tool_registry import (
    COACH_DRAFT_TOOLS,
    COACH_READ_TOOLS,
    CORE_HOT_TOOLS,
    PROGRESSIVE_DISCLOSURE_MAX_INITIAL,
    build_progressive_tool_surface,
    coach_tools_for_skill,
)


@pytest.mark.parametrize(
    "prompt",
    [
        "我想学第3章大概有哪些知识点，帮我排个计划",
        "帮我梳理一下 Agent 这一章",
        "这本书整体讲什么？先帮我拆一下学习任务",
        "帮我把今天的任务截止日期推迟两天，再看看第三章知识点",
    ],
)
def test_natural_study_queries_expose_two_layer_reading_tools_on_turn_one(prompt: str):
    assert "read_distilled_knowledge" in CORE_HOT_TOOLS
    assert "read_material" in CORE_HOT_TOOLS
    assert "search_materials" in CORE_HOT_TOOLS

    all_tools = coach_tools_for_skill(None, message=prompt)
    surface = build_progressive_tool_surface(all_tools, message=prompt)

    assert len(surface.initial_tools) <= PROGRESSIVE_DISCLOSURE_MAX_INITIAL
    assert "read_distilled_knowledge" in surface.initial_tools
    assert "read_material" in surface.initial_tools
    assert "search_materials" in surface.initial_tools


def test_two_layer_tool_descriptions_and_runtime_digest_labels():
    distill_desc = COACH_READ_TOOLS["read_distilled_knowledge"].description
    material_desc = COACH_READ_TOOLS["read_material"].description

    assert "一层" in distill_desc
    assert "read_material" in distill_desc
    assert "概览" in distill_desc and "知识点" in distill_desc

    assert "二层" in material_desc
    assert "公式" in material_desc and "代码" in material_desc
    assert "蒸馏" in material_desc

    # Also verify contextual editing of distillation still surfaces update_material_distillation
    # without spending a contextual slot on read_distilled_knowledge (now in CORE_HOT_TOOLS).
    all_enabled = {**COACH_READ_TOOLS, **COACH_DRAFT_TOOLS}
    surface = build_progressive_tool_surface(
        all_enabled,
        message="帮我修订一下这一章的蒸馏知识卡，顺便开启专注 25 分钟",
    )
    assert len(surface.initial_tools) <= PROGRESSIVE_DISCLOSURE_MAX_INITIAL
    assert "read_distilled_knowledge" in surface.initial_tools
    assert "update_material_distillation" in surface.initial_tools
    assert "start_pomodoro" in surface.initial_tools

    # Human-readable Chinese label in turn_runtime._digest_result
    assert _digest_result(
        "read_distilled_knowledge",
        {"status": "ok", "scope": "index", "materials": [{"material_id": 1}], "folders": [{"folder_path": "AI"}]},
    ).startswith("已蒸馏知识地图（目录）")
    assert _digest_result(
        "read_distilled_knowledge",
        {"status": "ok", "scope": "folder", "folder_path": "深入理解agent", "mental_models": [{"name": "Harness"}]},
    ).startswith("已蒸馏知识地图（文件夹「深入理解agent」）")
    assert _digest_result(
        "read_distilled_knowledge",
        {"status": "ok", "scope": "chapter", "chapter_title": "第3章 记忆机制", "concepts": [{"title": "KV Cache"}]},
    ).startswith("已蒸馏知识地图（第3章 记忆机制）")
    assert _digest_result(
        "read_distilled_knowledge",
        {"status": "not_found", "scope": "book", "message": "未找到匹配资料"},
    ).startswith("已蒸馏知识地图：")


@pytest.mark.asyncio
async def test_index_hint_two_layer_policy_and_budget_cap(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'hint_budget.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with sessions.begin() as db:
            db.add(User(id=1, username="u1", email="u1@test.invalid", hashed_password="x"))
            await db.flush()
            for idx in range(1, 16):
                db.add(Material(
                    id=idx,
                    user_id=1,
                    title=f"深度学习与系统架构经典教材第{idx}册.pdf",
                    file_type="pdf",
                    content="content",
                ))
            await db.flush()
            db.add(MaterialDistillation(
                user_id=1,
                material_id=1,
                chapter_id=None,
                scope="folder",
                scope_key="folder:arch_series",
                source_hash="h_folder",
                extractor_version=EXTRACTOR_VERSION,
                status="auto_verified",
                summary_index="跨册核心主线",
                payload_json={"folder_path": "系统架构合集", "mental_models": []},
            ))
            for idx in range(1, 16):
                db.add(MaterialDistillation(
                    user_id=1,
                    material_id=idx,
                    chapter_id=None,
                    scope="book",
                    scope_key="book",
                    source_hash=f"h_book_{idx}",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index=f"第{idx}册核心骨架",
                    payload_json={"mental_models": [], "concept_chain": [], "honest_limits": []},
                ))

        async with sessions() as db:
            hint = await build_distilled_knowledge_index_hint(db, 1)
            assert hint.startswith("[已静默蒸馏知识索引（渐进式按需读取）]")
            assert "read_distilled_knowledge" in hint
            assert "read_material" in hint
            assert "search_materials" in hint
            assert "两层渐进读取" in hint
            assert "等共 16 项" in hint
            assert len(hint) <= 640
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_execute_read_distilled_knowledge_across_index_book_document_chapter_folder(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'two_layer_scopes.db'}")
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
            db.add(Material(id=10, user_id=1, title="深入理解agent / 01-核心原理.pdf", file_type="pdf", content="book"))
            db.add(Material(id=11, user_id=1, title="深入理解agent / 02-工具调用笔记.md", file_type="md", content="doc"))
            await db.flush()
            db.add(Chapter(id=101, material_id=10, title="第3章 上下文工程与记忆", order_index=3, content="text", content_status="ready"))
            await db.flush()
            db.add_all([
                MaterialDistillation(
                    user_id=1,
                    material_id=10,
                    chapter_id=None,
                    scope="book",
                    scope_key="book",
                    source_hash="hb10",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="全书围绕状态外置、上下文预算与工具闭环展开。",
                    payload_json={
                        "mental_models": [{"name": "状态外置循环", "mechanism": "模型无状态，Harness 维护上下文"}],
                        "concept_chain": ["无状态推理 -> 上下文预算 -> 渐进工具加载"],
                        "honest_limits": ["不涵盖底层 Transformer 训练推导"],
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=10,
                    chapter_id=101,
                    scope="chapter",
                    scope_key="ch:101",
                    source_hash="hc101",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="第3章拆解稳定前缀缓存与分层按需读取。",
                    payload_json={
                        "concepts": [{
                            "title": "两层渐进读取",
                            "quote": "先看蒸馏骨架地图，再按需下钻原文细节。",
                            "requires": ["已有结构化蒸馏索引"],
                            "supports": "在不牺牲原文精度的前提下大幅压缩首轮上下文开销",
                            "does_not_establish": ["蒸馏卡可完全替代原文公式推导"],
                            "rubric": "能区分何时读蒸馏地图、何时回查原文",
                            "counterexample": "直接用摘要代替原文精确代码参数导致报错",
                            "probe": "如果用户要核对边界条件公式，应该停在蒸馏卡还是回查原文？",
                        }],
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=11,
                    chapter_id=None,
                    scope="document",
                    scope_key="doc",
                    source_hash="hd11",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="整篇讲清工具 Schema 设计与失败降级。",
                    payload_json={
                        "concepts": [{
                            "title": "渐进工具披露",
                            "quote": "首轮只暴露核心高频工具，其余按需展开。",
                            "requires": ["存在 load_tools 通道"],
                            "supports": "降低首轮工具选择干扰",
                            "does_not_establish": ["热工具越少越好"],
                            "counterexample": "把高频读图谱工具藏在冷池导致首轮盲读全文",
                            "probe": "为什么高频核心工具应常驻首轮？",
                        }],
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=10,
                    chapter_id=None,
                    scope="folder",
                    scope_key="folder:agent_pack",
                    source_hash="hf10",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="同文件夹两份资料共同收敛到低噪上下文与按需下钻。",
                    payload_json={
                        "folder_path": "深入理解agent",
                        "mental_models": [{"name": "上下文分层治理", "mechanism": "索引常驻、细节按需"}],
                        "concept_chain": ["分层索引 -> 工具直达 -> 细节按需回查"],
                        "honest_limits": ["仅覆盖本文件夹已蒸馏两篇资料"],
                        "source_material_ids": [10, 11],
                        "source_material_titles": ["深入理解agent / 01-核心原理.pdf", "深入理解agent / 02-工具调用笔记.md"],
                    },
                ),
            ])

        idx_res = await execute_read_distilled_knowledge_tool(1, {"scope": "index"})
        assert idx_res["status"] == "ok"
        assert len(idx_res["folders"]) == 1
        assert len(idx_res["materials"]) == 2

        book_res = await execute_read_distilled_knowledge_tool(1, {"scope": "book", "material_id": 10})
        assert book_res["status"] == "ok"
        assert book_res["scope"] == "book"
        assert len(book_res["mental_models"]) == 1
        assert len(book_res["distilled_chapters"]) == 1

        # Both scope="document" and scope="book" cleanly serve single-document distillations
        doc_res = await execute_read_distilled_knowledge_tool(1, {"scope": "document", "material_id": 11})
        assert doc_res["status"] == "ok"
        assert doc_res["scope"] == "document"
        assert len(doc_res["document_concepts"]) == 1
        assert "counterexample" in doc_res["document_concepts"][0]

        doc_indep = await execute_read_distilled_knowledge_tool(
            1, {"scope": "document", "material_id": 11}, independent=True,
        )
        assert doc_indep["status"] == "ok"
        assert "counterexample" not in doc_indep["document_concepts"][0]
        assert "probe" not in doc_indep["document_concepts"][0]

        ch_res = await execute_read_distilled_knowledge_tool(1, {"scope": "chapter", "chapter_id": 101})
        assert ch_res["status"] == "ok"
        assert ch_res["concepts"][0]["title"] == "两层渐进读取"
        assert ch_res["concepts"][0]["counterexample"]

        folder_res = await execute_read_distilled_knowledge_tool(1, {"scope": "folder", "query": "深入理解agent"})
        assert folder_res["status"] == "ok"
        assert folder_res["folder_path"] == "深入理解agent"
        assert len(folder_res["source_materials"]) == 2

        # Owner isolation enforced across scopes
        outsider = await execute_read_distilled_knowledge_tool(2, {"scope": "folder", "query": "深入理解agent"})
        assert outsider["status"] == "not_found"
    finally:
        await engine.dispose()


def test_difficulty_profile_validation_normalization_and_backward_compat():
    # Canonical & Chinese tier normalization
    assert DifficultyProfile(tier="foundation").tier == "foundation"
    assert DifficultyProfile(tier="基础").tier == "foundation"
    assert DifficultyProfile(tier="中阶").tier == "intermediate"
    assert DifficultyProfile(tier="中等").tier == "intermediate"
    assert DifficultyProfile(tier="拔高").tier == "advanced"
    assert DifficultyProfile(tier="进阶").tier == "advanced"
    assert DifficultyProfile(tier="高阶").tier == "advanced"
    assert DifficultyProfile(tier="阶梯").tier == "mixed"
    assert DifficultyProfile(tier="混合").tier == "mixed"
    assert DifficultyProfile(tier="从基础到拔高").tier == "mixed"
    # Partial / noisy / overlong values never fail validation
    noisy = DifficultyProfile.model_validate({
        "tier": "未知级别",
        "concept_depth": "深" * 400,
        "exercise_difficulty": None,
        "audience_hint": ["高二同步", "一轮复习"],
    })
    assert noisy.tier == "intermediate"
    assert len(noisy.concept_depth) == 240
    assert noisy.exercise_difficulty == ""
    assert "高二同步" in noisy.audience_hint

    # Backward compatibility when omitted (v1/v2 legacy payloads)
    ch_legacy = ChapterDistillationOutput.model_validate({"summary_index": "旧版章节", "concepts": []})
    doc_legacy = DocumentDistillationOutput.model_validate({"summary_index": "旧版整篇", "concepts": []})
    book_legacy = BookDistillationOutput.model_validate({"summary_index": "旧版全书", "mental_models": []})
    assert ch_legacy.difficulty_profile is None
    assert doc_legacy.difficulty_profile is None
    assert book_legacy.difficulty_profile is None

    # Empty dict degrades cleanly to None instead of fabricating a profile
    ch_empty_dp = ChapterDistillationOutput.model_validate({
        "summary_index": "空画像",
        "concepts": [],
        "difficulty_profile": {},
    })
    assert ch_empty_dp.difficulty_profile is None

    # Prompt instructions explicitly cover difficulty_profile and no-fabrication rule
    for prompt_text in (CHAPTER_SYSTEM_PROMPT, BOOK_SYSTEM_PROMPT):
        assert "difficulty_profile" in prompt_text
        assert "concept_depth" in prompt_text
        assert "exercise_difficulty" in prompt_text
        assert "audience_hint" in prompt_text
        assert "严禁编造" in prompt_text

    # verify_chapter_distillation & lossless book merge preserve difficulty_profile
    source = "若函数 f(x) 在闭区间 [a,b] 上连续且 f(a)f(b)<0，则在开区间 (a,b) 内至少存在一个零点。"
    verified, status = verify_chapter_distillation(
        source,
        {
            "summary_index": "零点存在定理与反例边界。",
            "difficulty_profile": {
                "tier": "拔高",
                "concept_depth": "强调严格前提与构造反例",
                "exercise_difficulty": "压轴综合题",
                "audience_hint": "二轮强化",
            },
            "concepts": [{
                "title": "零点存在定理",
                "quote": "若函数 f(x) 在闭区间 [a,b] 上连续且 f(a)f(b)<0，则在开区间 (a,b) 内至少存在一个零点。",
                "requires": ["闭区间连续", "端点异号"],
                "supports": "开区间内至少存在一个零点",
                "does_not_establish": ["不能推出零点唯一"],
            }],
        },
        chapter_id=1,
        source_hash_val="abcdef1234567890",
    )
    assert status == "auto_verified"
    assert verified["difficulty_profile"]["tier"] == "advanced"
    assert verified["difficulty_profile"]["exercise_difficulty"] == "压轴综合题"

    merged_book = _merge_book_skeletons_deterministically([
        {
            "summary_index": "上册基础",
            "mental_models": [{"name": "模型A", "mechanism": "直觉机制A"}],
            "difficulty_profile": {
                "tier": "foundation",
                "concept_depth": "直觉引入",
                "exercise_difficulty": "基础例题",
                "audience_hint": "入门",
            },
        },
        {
            "summary_index": "下册拔高",
            "mental_models": [{"name": "模型B", "mechanism": "深度推导B"}],
            "difficulty_profile": {
                "tier": "advanced",
                "concept_depth": "严格证明",
                "exercise_difficulty": "压轴综合题",
                "audience_hint": "冲刺",
            },
        },
    ])
    assert merged_book["difficulty_profile"]["tier"] == "mixed"
    assert "直觉引入" in merged_book["difficulty_profile"]["concept_depth"]
    assert "严格证明" in merged_book["difficulty_profile"]["concept_depth"]
    assert "压轴综合题" in merged_book["difficulty_profile"]["exercise_difficulty"]


def test_format_chapter_distillation_for_prompt_with_and_without_difficulty_profile():
    base_concepts = [{
        "title": "梯度下降",
        "requires": ["目标函数可微"],
        "supports": "沿负梯度方向可获得局部最速下降方向",
        "does_not_establish": ["不能保证收敛到全局最优"],
        "rubric": "能解释局部最优与步长选择",
    }]

    # Without difficulty_profile -> stays clean (no 难度分层 line)
    plain = format_chapter_distillation_for_prompt({
        "summary_index": "优化入门",
        "concepts": base_concepts,
    })
    assert "难度分层：" not in plain

    # With full difficulty_profile -> renders concise 1-line note
    with_full = format_chapter_distillation_for_prompt({
        "summary_index": "凸优化与梯度下降",
        "difficulty_profile": {
            "tier": "拔高",
            "concept_depth": "含 Lipschitz 连续收敛证明",
            "exercise_difficulty": "中高难度推导题",
            "audience_hint": "进阶复习",
        },
        "concepts": base_concepts,
    })
    assert "难度分层：拔高（概念：含 Lipschitz 连续收敛证明；习题：中高难度推导题）" in with_full

    # Independent retest mode still keeps non-spoiler difficulty note
    with_full_indep = format_chapter_distillation_for_prompt(
        {
            "summary_index": "凸优化与梯度下降",
            "difficulty_profile": {
                "tier": "foundation",
                "concept_depth": "直觉图解与基础步骤",
                "exercise_difficulty": "",
                "audience_hint": "初学入门",
            },
            "concepts": base_concepts,
        },
        independent=True,
    )
    assert "难度分层：基础（概念：直觉图解与基础步骤）" in with_full_indep
    assert "习题：" not in with_full_indep


def test_tool_registry_describes_multi_source_folder_routing():
    desc = COACH_READ_TOOLS["read_distilled_knowledge"].description
    assert "foundation/intermediate/advanced" in desc
    assert "source_profiles" in desc
    assert "topic_routing_map" in desc
    assert "material_id/chapter_id" in desc
    assert "perspectives_and_tensions" in desc
    assert "取长补短" in desc


@pytest.mark.asyncio
async def test_difficulty_profile_and_multi_book_folder_routing_across_tools_and_overview(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'multi_book_diff.db'}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(dbmod, "async_session_maker", sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        owner = User(id=1, username="owner", email="owner@test.invalid", hashed_password="x")
        async with sessions.begin() as db:
            db.add(owner)
            await db.flush()
            db.add_all([
                Material(id=20, user_id=1, title="考研高数合集 / 汤家凤基础讲义.pdf", file_type="pdf", content="book1"),
                Material(id=21, user_id=1, title="考研高数合集 / 张宇18讲强化.pdf", file_type="pdf", content="book2"),
                Material(id=22, user_id=1, title="单篇精读 / 泰勒展开笔记.md", file_type="md", content="doc1"),
                Material(id=23, user_id=1, title="旧版教材.pdf", file_type="pdf", content="legacy"),
            ])
            await db.flush()
            db.add_all([
                Chapter(id=201, material_id=20, title="第2章 极限与连续", order_index=2, content="c1", content_status="ready"),
                Chapter(id=211, material_id=21, title="第2讲 极限计算技巧", order_index=2, content="c2", content_status="ready"),
            ])
            await db.flush()
            db.add_all([
                MaterialDistillation(
                    user_id=1,
                    material_id=20,
                    chapter_id=None,
                    scope="book",
                    scope_key="book",
                    source_hash="hb20",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="重基础步骤与规范化计算训练。",
                    payload_json={
                        "mental_models": [{"name": "等价无穷小替换规范", "mechanism": "乘除直接替，加减需高阶余项校验"}],
                        "concept_chain": ["极限定义 -> 四则运算 -> 等价替换"],
                        "honest_limits": ["压轴证明题偏少"],
                        "difficulty_profile": {
                            "tier": "foundation",
                            "concept_depth": "定义细拆与规范推导",
                            "exercise_difficulty": "基础到中等计算题",
                            "audience_hint": "一轮基础夯实",
                        },
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=20,
                    chapter_id=201,
                    scope="chapter",
                    scope_key="ch:201",
                    source_hash="hc201",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="极限保号性与夹逼准则基础步骤。",
                    payload_json={
                        "difficulty_profile": {
                            "tier": "基础",
                            "concept_depth": "循序渐进推导",
                            "exercise_difficulty": "基础例题为主",
                            "audience_hint": "入门必刷",
                        },
                        "concepts": [{
                            "title": "局部保号性",
                            "quote": "若极限大于零，则在某去心邻域内函数值恒正。",
                            "requires": ["极限存在且严格大于零"],
                            "supports": "存在去心邻域使函数保号",
                            "does_not_establish": ["不能推出全定义域恒正"],
                        }],
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=21,
                    chapter_id=None,
                    scope="book",
                    scope_key="book",
                    source_hash="hb21",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="强调用泰勒展开与反例视角秒杀复杂极限。",
                    payload_json={
                        "mental_models": [{"name": "泰勒统一降维", "mechanism": "把加减抵消统一转化为同阶多项式主部"}],
                        "concept_chain": ["泰勒主部 -> 洛必达避坑 -> 压轴证明"],
                        "honest_limits": ["默认读者已掌握基础求导"],
                        "difficulty_profile": {
                            "tier": "advanced",
                            "concept_depth": "高观点提炼与反例辨析",
                            "exercise_difficulty": "强化难题与压轴题",
                            "audience_hint": "二轮强化拔高",
                        },
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=22,
                    chapter_id=None,
                    scope="document",
                    scope_key="doc",
                    source_hash="hd22",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="一页看懂泰勒展开展到第几阶。",
                    payload_json={
                        "difficulty_profile": {
                            "tier": "intermediate",
                            "concept_depth": "上下同阶原则拆解",
                            "exercise_difficulty": "",
                            "audience_hint": "中阶提速",
                        },
                        "concepts": [{
                            "title": "上下同阶原则",
                            "quote": "分子分母展开到首次出现非零主部为止。",
                            "requires": ["分式极限 0/0 型"],
                            "supports": "避免漏项或冗余展开",
                            "does_not_establish": ["不能忽略皮亚诺余项阶数"],
                        }],
                    },
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=23,
                    chapter_id=None,
                    scope="book",
                    scope_key="book",
                    source_hash="hb23",
                    extractor_version="v1",
                    status="auto_verified",
                    summary_index="旧版无难度画像骨架。",
                    payload_json={"mental_models": [], "concept_chain": [], "honest_limits": []},
                ),
                MaterialDistillation(
                    user_id=1,
                    material_id=20,
                    chapter_id=None,
                    scope="folder",
                    scope_key="folder:gaoshu_pack",
                    source_hash="hf20",
                    extractor_version=EXTRACTOR_VERSION,
                    status="auto_verified",
                    summary_index="基础讲义打地基、18讲做强化拔高，按主题互补路由。",
                    payload_json={
                        "folder_path": "考研高数合集",
                        "collection_mode": "parallel_multi_source",
                        "mental_models": [{"name": "极限双阶路线", "mechanism": "先用规范替换夯基，再用泰勒主部提速"}],
                        "concept_chain": ["极限基础 -> 等价替换 -> 泰勒高阶主部"],
                        "honest_limits": ["仅覆盖本合集内两本讲义"],
                        "source_material_ids": [20, 21],
                        "source_material_titles": [
                            "考研高数合集 / 汤家凤基础讲义.pdf",
                            "考研高数合集 / 张宇18讲强化.pdf",
                        ],
                        "source_profiles": [
                            {
                                "material_id": 20,
                                "title": "考研高数合集 / 汤家凤基础讲义.pdf",
                                "difficulty_tier": "foundation",
                                "difficulty_note": "步骤细、基础题全",
                                "style_tags": ["基础夯实", "步骤规范"],
                                "strengths": ["概念展开稳扎稳打"],
                                "weak_or_brief_areas": ["压轴技巧较少"],
                            },
                            {
                                "material_id": 21,
                                "title": "考研高数合集 / 张宇18讲强化.pdf",
                                "difficulty_tier": "advanced",
                                "difficulty_note": "方法抽象度高、难题密集",
                                "style_tags": ["强化拔高", "方法提炼"],
                                "strengths": ["泰勒降维与反例总结透彻"],
                                "weak_or_brief_areas": ["基础铺垫简略"],
                            },
                        ],
                        "topic_routing_map": [
                            {
                                "topic": "0/0 型极限计算",
                                "recommended_sources": [
                                    {
                                        "material_id": 20,
                                        "chapter_id": 201,
                                        "title": "考研高数合集 / 汤家凤基础讲义.pdf",
                                        "chapter_title": "第2章 极限与连续",
                                        "difficulty_tier": "foundation",
                                        "best_for": "先建立标准解题套路",
                                        "reason": "基础步骤与易错边界最清晰",
                                    },
                                    {
                                        "material_id": 21,
                                        "chapter_id": 211,
                                        "title": "考研高数合集 / 张宇18讲强化.pdf",
                                        "chapter_title": "第2讲 极限计算技巧",
                                        "difficulty_tier": "advanced",
                                        "best_for": "攻克高阶抵消与压轴变式",
                                        "reason": "泰勒主部统一解法覆盖更广",
                                    },
                                ],
                            },
                        ],
                        "perspectives_and_tensions": [
                            {
                                "topic": "洛必达法则 vs 泰勒展开优先顺序",
                                "viewpoints": [
                                    {"material_id": 20, "title": "汤家凤基础讲义", "angle": "优先化简与等价替换再谨慎用洛必达"},
                                    {"material_id": 21, "title": "张宇18讲强化", "angle": "遇到加减抵消直接泰勒一步到位"},
                                ],
                                "synthesis": "基础题用等价替换更省心，遇到加减高阶抵消时切换到泰勒展开最稳妥。",
                            },
                        ],
                    },
                ),
            ])

        # 1) scope="index" exposes difficulty_tier on materials & collection_mode on folders
        idx_res = await execute_read_distilled_knowledge_tool(1, {"scope": "index"})
        assert idx_res["status"] == "ok"
        assert idx_res["folders"][0]["collection_mode"] == "parallel_multi_source"
        mat_by_id = {m["material_id"]: m for m in idx_res["materials"]}
        assert mat_by_id[20]["difficulty_tier"] == "foundation"
        assert mat_by_id[21]["difficulty_tier"] == "advanced"
        assert mat_by_id[22]["difficulty_tier"] == "intermediate"
        assert "difficulty_tier" not in mat_by_id[23]

        # 2) scope="book" / "document" / "chapter" surface difficulty_profile (and omit on legacy)
        book_res = await execute_read_distilled_knowledge_tool(1, {"scope": "book", "material_id": 20})
        assert book_res["difficulty_profile"]["tier"] == "foundation"
        assert book_res["distilled_chapters"][0]["difficulty_tier"] == "foundation"

        doc_res = await execute_read_distilled_knowledge_tool(1, {"scope": "document", "material_id": 22})
        assert doc_res["difficulty_profile"]["tier"] == "intermediate"
        assert doc_res["difficulty_profile"]["exercise_difficulty"] == ""

        ch_res = await execute_read_distilled_knowledge_tool(1, {"scope": "chapter", "chapter_id": 201})
        assert ch_res["difficulty_profile"]["tier"] == "foundation"
        assert ch_res["difficulty_profile"]["exercise_difficulty"] == "基础例题为主"

        legacy_book_res = await execute_read_distilled_knowledge_tool(1, {"scope": "book", "material_id": 23})
        assert "difficulty_profile" not in legacy_book_res

        # 3) scope="folder" surfaces full multi-source routing contract
        folder_res = await execute_read_distilled_knowledge_tool(1, {"scope": "folder", "query": "考研高数合集"})
        assert folder_res["status"] == "ok"
        assert folder_res["collection_mode"] == "parallel_multi_source"
        assert folder_res["source_material_ids"] == [20, 21]
        assert len(folder_res["source_materials"]) == 2
        assert len(folder_res["source_profiles"]) == 2
        assert folder_res["source_profiles"][0]["difficulty_tier"] == "foundation"
        assert folder_res["source_profiles"][1]["difficulty_tier"] == "advanced"
        assert len(folder_res["topic_routing_map"]) == 1
        assert folder_res["topic_routing_map"][0]["recommended_sources"][1]["chapter_id"] == 211
        assert len(folder_res["perspectives_and_tensions"]) == 1
        assert folder_res["perspectives_and_tensions"][0]["synthesis"]

        # 4) Single-material overview API surfaces difficulty_profile at top-level + book/document/chapter
        async with sessions() as db:
            ov_book = await get_material_distillation_overview(20, db=db, current_user=owner)
            assert ov_book["difficulty_profile"]["tier"] == "foundation"
            assert ov_book["book"]["difficulty_profile"]["tier"] == "foundation"
            assert ov_book["book"]["payload"]["difficulty_profile"]["tier"] == "foundation"
            assert ov_book["chapters"][0]["difficulty_profile"]["tier"] == "foundation"

            ov_doc = await get_material_distillation_overview(22, db=db, current_user=owner)
            assert ov_doc["difficulty_profile"]["tier"] == "intermediate"
            assert ov_doc["document"]["difficulty_profile"]["tier"] == "intermediate"
            assert ov_doc["document"]["payload"]["difficulty_profile"]["tier"] == "intermediate"

            ov_legacy = await get_material_distillation_overview(23, db=db, current_user=owner)
            assert ov_legacy["difficulty_profile"] is None
            assert ov_legacy["book"]["difficulty_profile"] is None
    finally:
        await engine.dispose()
