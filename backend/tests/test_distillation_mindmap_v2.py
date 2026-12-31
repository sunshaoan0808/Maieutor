"""Tests for Distillation v2 zero-LLM mindmap builders (chapter, whole-book, workspace, folder)."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.material import Chapter, FolderMindmap, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.services.chapter_mindmap_service import (
    build_book_distillation_mindmap,
    build_book_outline_mindmap,
    build_chapter_distillation_mindmap,
    build_distillation_concept_lines,
    merge_material_mindmaps,
)
from app.services.folder_mindmap_service import (
    get_folder_mindmap,
    merge_folder_mindmaps,
    update_folder_mindmap,
)
from app.services.material_workspace_service import get_material_workspace


def _folder_key(norm_slash_path: str) -> str:
    return f"folder:{hashlib.sha256(norm_slash_path.encode('utf-8')).hexdigest()[:16]}"


@pytest_asyncio.fixture
async def db_sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'distill_maps.sqlite'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as db:
            db.add(User(id=1, username="learner", email="learner@example.invalid", hashed_password="h"))
        yield sessions
    finally:
        await engine.dispose()


def test_build_distillation_concept_lines_and_chapter_mindmap():
    payload = {
        "summary_index": "本章聚焦极限与连续的核心前提和常见过度推断。",
        "concepts": [
            {
                "title": "介值定理 (IVT)",
                "core_intuition": "连续曲线跨过目标高度时必然至少交一次",
                "requires": ["函数在闭区间[a,b]上连续", "端点值异号"],
                "does_not_establish": ["不能保证零点唯一", "开区间不适用"],
            },
            {
                "title": "介值定理 (IVT)",
                "core_intuition": "重复标题应去重",
            },
            {
                "title": "课后习题",
                "core_intuition": "非知识点应过滤",
            },
            {
                "title": "实验2-1：Python验证",
                "core_intuition": "实验条目应过滤",
            },
            {
                "title": "局部保号性",
                "core_intuition": "极限严格大于零则在足够小邻域内仍大于零",
                "requires": ["极限存在且不为零"],
                "does_not_establish": [],
            },
        ],
    }

    lines = build_distillation_concept_lines(payload, base_indent=4, include_details=True)
    assert "    介值定理 （IVT）" in lines
    assert lines.count("    介值定理 （IVT）") == 1
    assert "      直觉：连续曲线跨过目标高度时必然至少交一次" in lines
    assert "      前提：函数在闭区间【a,b】上连续" in lines
    assert "      边界：不能保证零点唯一" in lines
    assert "    局部保号性" in lines
    assert all("课后习题" not in ln for ln in lines)
    assert all("实验2-1" not in ln for ln in lines)

    compact_lines = build_distillation_concept_lines(payload, base_indent=4, include_details=False)
    assert compact_lines == ["    介值定理 （IVT）", "    局部保号性"]

    capped_lines = build_distillation_concept_lines(payload, base_indent=4, include_details=False, max_concepts=1)
    assert capped_lines == ["    介值定理 （IVT）"]

    chapter_mm = build_chapter_distillation_mindmap("第1章 极限与连续(核心)", payload)
    assert chapter_mm.startswith("mindmap\n  root((第1章 极限与连续（核心）))")
    assert "    介值定理 （IVT）" in chapter_mm
    assert "      直觉：连续曲线跨过目标高度时必然至少交一次" in chapter_mm
    assert "      前提：函数在闭区间【a,b】上连续" in chapter_mm
    assert "      边界：不能保证零点唯一" in chapter_mm
    assert "课后习题" not in chapter_mm
    assert "实验2-1" not in chapter_mm

    assert build_chapter_distillation_mindmap("空章", None) == ""
    assert build_chapter_distillation_mindmap("仅习题", {"concepts": [{"title": "研究延伸"}, {"title": "思考题"}]}) == ""


def test_build_book_distillation_mindmap_progressive_merge_and_custom_preservation():
    ch1 = SimpleNamespace(id=1, parent_id=None, order_index=0, title="第1章 梯度下降", mindmap_source=None)
    ch2 = SimpleNamespace(id=2, parent_id=None, order_index=1, title="第2章 反向传播", mindmap_source=None)
    ch3 = SimpleNamespace(id=3, parent_id=None, order_index=2, title="第3章 注意力机制", mindmap_source=None)
    fluff = SimpleNamespace(id=4, parent_id=None, order_index=3, title="课后习题", mindmap_source=None)

    distills = {
        1: {
            "concepts": [
                {
                    "title": "学习率与步长权衡",
                    "core_intuition": "步子太大震荡发散，太小收敛缓慢",
                    "requires": ["目标函数可微"],
                }
            ]
        },
        2: {
            "concepts": [
                {
                    "title": "链式法则复用",
                    "core_intuition": "从输出端反向累乘局部梯度避免重复计算",
                }
            ]
        },
    }
    book_distill = {
        "mental_models": [
            {
                "name": "计算图梯度流",
                "mechanism": "前向缓存中间量，反向沿边回传偏导",
                "when_to_use": "定位梯度消失或爆炸层",
            },
            {
                "name": "容量与泛化平衡",
                "mechanism": "",
                "when_to_use": "判断欠拟合与过拟合瓶颈",
            },
        ]
    }

    # 1. Zero distillations & zero custom maps -> outline, byte-identical to merge_material_mindmaps
    plain = build_book_distillation_mindmap("深度学习精要", [ch1, ch2, ch3, fluff])
    legacy = merge_material_mindmaps("深度学习精要", [ch1, ch2, ch3, fluff])
    assert plain["merged_mindmap_source"] == legacy["merged_mindmap_source"]
    assert plain["mindmap_origin"] == "outline"
    assert plain["chapters_with_mindmap"] == 0
    assert plain["chapters_from_distillation"] == 0

    # 2. Partial distillation (2 of 3 chapters distilled, no book models) -> hybrid
    partial = build_book_distillation_mindmap(
        "深度学习精要",
        [ch1, ch2, ch3, fluff],
        chapter_distillations_by_id=distills,
    )
    assert partial["mindmap_origin"] == "hybrid"
    assert partial["chapters_from_distillation"] == 2
    assert partial["chapters_with_mindmap"] == 0
    assert "学习率与步长权衡" in partial["merged_mindmap_source"]
    assert "直觉：步子太大震荡发散，太小收敛缓慢" in partial["merged_mindmap_source"]
    assert "第3章 注意力机制" in partial["merged_mindmap_source"]
    assert "课后习题" not in partial["merged_mindmap_source"]

    # 3. Full distillation + book mental models -> distillation with leading 核心心智模型 branch
    full_distills = {
        **distills,
        3: {"concepts": [{"title": "缩放点积注意力", "core_intuition": "除以根号维度防止 Softmax 梯度饱和"}]},
    }
    full = build_book_distillation_mindmap(
        "深度学习精要",
        [ch1, ch2, ch3],
        chapter_distillations_by_id=full_distills,
        book_distillation=book_distill,
    )
    src = full["merged_mindmap_source"]
    assert full["mindmap_origin"] == "distillation"
    assert full["chapters_from_distillation"] == 3
    assert full["chapters_with_mindmap"] == 0
    assert "    核心心智模型" in src
    assert "      计算图梯度流" in src
    assert "        前向缓存中间量，反向沿边回传偏导" in src
    assert "      容量与泛化平衡" in src
    assert "        判断欠拟合与过拟合瓶颈" in src
    assert src.index("核心心智模型") < src.index("第1章 梯度下降")

    # 4. Saved user chapter mindmap NEVER overwritten by chapter distillation -> hybrid
    ch1_custom = SimpleNamespace(
        id=1,
        parent_id=None,
        order_index=0,
        title="第1章 梯度下降",
        mindmap_source="mindmap\n  root((第1章 梯度下降))\n    我的手写笔记节点\n      动量项抑制锯齿",
    )
    hybrid = build_book_distillation_mindmap(
        "深度学习精要",
        [ch1_custom, ch2, ch3],
        chapter_distillations_by_id=full_distills,
        book_distillation=book_distill,
    )
    assert hybrid["mindmap_origin"] == "hybrid"
    assert hybrid["chapters_with_mindmap"] == 1
    assert hybrid["chapters_from_distillation"] == 2
    assert "我的手写笔记节点" in hybrid["merged_mindmap_source"]
    assert "动量项抑制锯齿" in hybrid["merged_mindmap_source"]
    assert "学习率与步长权衡" not in hybrid["merged_mindmap_source"]
    assert "链式法则复用" in hybrid["merged_mindmap_source"]

    # 5. Only saved user mindmap (no distillations) -> custom
    custom_only = build_book_distillation_mindmap("深度学习精要", [ch1_custom, ch2])
    assert custom_only["mindmap_origin"] == "custom"
    assert custom_only["chapters_with_mindmap"] == 1
    assert custom_only["chapters_from_distillation"] == 0

    # 6. Large book (> 12 chapters) omits per-concept intuition leaves to stay crisp
    many_chapters = [
        SimpleNamespace(id=100 + i, parent_id=None, order_index=i, title=f"第{i + 1}章 主题{i + 1}", mindmap_source=None)
        for i in range(14)
    ]
    many_distills = {
        100: {"concepts": [{"title": "核心概念A", "core_intuition": "大书不应展开直觉叶子"}]}
    }
    big_book = build_book_distillation_mindmap(
        "巨著",
        many_chapters,
        chapter_distillations_by_id=many_distills,
    )
    assert "核心概念A" in big_book["merged_mindmap_source"]
    assert "直觉：大书不应展开直觉叶子" not in big_book["merged_mindmap_source"]


def test_build_book_distillation_mindmap_single_doc_and_custom_guard():
    doc_payload = {
        "concepts": [
            {
                "title": "上下文腐化",
                "core_intuition": "无关信息堆积稀释模型注意力分配",
                "requires": ["长对话窗口内持续拼接历史"],
                "does_not_establish": ["上下文越短并非总是越好"],
            }
        ]
    }

    # Case A1: 0 chapters + document distillation
    res_no_ch = build_book_distillation_mindmap("上下文工程单篇", [], document_distillation=doc_payload)
    assert res_no_ch["mindmap_origin"] == "distillation"
    assert res_no_ch["chapters_from_distillation"] == 0
    assert res_no_ch["chapters_with_mindmap"] == 0
    assert "    上下文腐化" in res_no_ch["merged_mindmap_source"]
    assert "      直觉：无关信息堆积稀释模型注意力分配" in res_no_ch["merged_mindmap_source"]
    assert "      前提：长对话窗口内持续拼接历史" in res_no_ch["merged_mindmap_source"]
    assert "      边界：上下文越短并非总是越好" in res_no_ch["merged_mindmap_source"]

    # Case A2: 1 chapter without custom mindmap or chapter distillation -> document distillation
    only_ch = SimpleNamespace(id=51, parent_id=None, order_index=0, title="全文", mindmap_source=None)
    res_one_ch = build_book_distillation_mindmap("上下文工程单篇", [only_ch], document_distillation=doc_payload)
    assert res_one_ch["mindmap_origin"] == "distillation"
    assert res_one_ch["chapters_from_distillation"] == 1
    assert "    上下文腐化" in res_one_ch["merged_mindmap_source"]

    # Case A3: 1 chapter WITH custom mindmap -> strictly preserve custom mindmap!
    only_custom = SimpleNamespace(
        id=51,
        parent_id=None,
        order_index=0,
        title="全文",
        mindmap_source="mindmap\n  root((全文))\n    用户自绘导图节点",
    )
    res_custom = build_book_distillation_mindmap("上下文工程单篇", [only_custom], document_distillation=doc_payload)
    assert res_custom["mindmap_origin"] == "custom"
    assert res_custom["chapters_with_mindmap"] == 1
    assert res_custom["chapters_from_distillation"] == 0
    assert "用户自绘导图节点" in res_custom["merged_mindmap_source"]
    assert "上下文腐化" not in res_custom["merged_mindmap_source"]


@pytest.mark.asyncio
async def test_get_material_workspace_distillation_v2_preference_and_protections(db_sessions):
    now = datetime(2026, 12, 29, 8, 0, 0)
    custom_book_map = "mindmap\n  root((操作系统原理))\n    我的自定义全书导图骨架"

    async with db_sessions.begin() as db:
        mat = Material(
            id=10,
            user_id=1,
            title="操作系统原理",
            file_type="pdf",
            content_status="extracted",
            outline_status="ready",
            book_mindmap_source=custom_book_map,
        )
        single_doc = Material(
            id=20,
            user_id=1,
            title="KV Cache 精讲.md",
            file_type="md",
            content="# KV Cache\n缓存历史键值对减少重复计算。",
            content_status="extracted",
            outline_status="ready",
        )
        db.add_all([mat, single_doc])
        await db.flush()

        ch1 = Chapter(id=101, material_id=10, title="第1章 进程与线程", order_index=0, content="进程是资源分配单位")
        ch2 = Chapter(id=102, material_id=10, title="第2章 虚拟内存", order_index=1, content="分页与缺页中断")
        ch3 = Chapter(
            id=103,
            material_id=10,
            title="第3章 文件系统",
            order_index=2,
            content="inode与日志",
            mindmap_source="mindmap\n  root((第3章 文件系统))\n    我的手写inode笔记",
        )
        db.add_all([ch1, ch2, ch3])
        await db.flush()

        # Chapter 101: older v2 vs newer v1 -> v2 MUST win!
        db.add_all([
            MaterialDistillation(
                user_id=1,
                material_id=10,
                chapter_id=101,
                scope="chapter",
                scope_key="ch:101",
                source_hash="h101-v1",
                extractor_version="v1",
                status="auto_verified",
                summary_index="旧版v1摘要",
                payload_json={"concepts": [{"title": "旧版V1概念不应选中", "core_intuition": "旧版"}]},
                updated_at=now + timedelta(hours=2),
            ),
            MaterialDistillation(
                user_id=1,
                material_id=10,
                chapter_id=101,
                scope="chapter",
                scope_key="ch:101",
                source_hash="h101-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="新版v2摘要",
                payload_json={
                    "concepts": [
                        {
                            "title": "上下文切换开销",
                            "core_intuition": "保存恢复寄存器与TLB冲刷带来真实成本",
                            "requires": ["多任务抢占调度"],
                            "does_not_establish": ["线程数越多吞吐并非越高"],
                        }
                    ]
                },
                updated_at=now,
            ),
            # Chapter 102: disabled distillation MUST be skipped!
            MaterialDistillation(
                user_id=1,
                material_id=10,
                chapter_id=102,
                scope="chapter",
                scope_key="ch:102",
                source_hash="h102-disabled",
                extractor_version="v2",
                status="disabled",
                summary_index="已停用",
                payload_json={"concepts": [{"title": "已禁用概念不可出现"}]},
                updated_at=now,
            ),
            # Chapter 103: human_confirmed v2 distillation exists, but ch3 has saved user mindmap
            MaterialDistillation(
                user_id=1,
                material_id=10,
                chapter_id=103,
                scope="chapter",
                scope_key="ch:103",
                source_hash="h103-v2",
                extractor_version="v2",
                status="human_confirmed",
                summary_index="文件系统摘要",
                payload_json={"concepts": [{"title": "写前日志崩溃恢复", "core_intuition": "先记账再改盘"}]},
                updated_at=now,
            ),
            # Book-level v2 distillation
            MaterialDistillation(
                user_id=1,
                material_id=10,
                chapter_id=None,
                scope="book",
                scope_key="book",
                source_hash="hbook-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="全书骨架",
                payload_json={
                    "mental_models": [
                        {"name": "虚拟化与隔离抽象", "mechanism": "把有限物理硬件映射为独立逻辑视图"}
                    ]
                },
                updated_at=now,
            ),
            # Single-doc v2 distillation
            MaterialDistillation(
                user_id=1,
                material_id=20,
                chapter_id=None,
                scope="document",
                scope_key="doc",
                source_hash="hdoc-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="KV Cache 索引",
                payload_json={
                    "concepts": [
                        {
                            "title": "前缀KV复用",
                            "core_intuition": "固定系统提示词可命中历史键值避免重算",
                            "requires": ["前缀字节级一致"],
                        }
                    ]
                },
                updated_at=now,
            ),
        ])

    async with db_sessions() as db:
        ws = await get_material_workspace(db, 1, 10)
        # Custom book_mindmap_source preserved unchanged and DB not mutated
        assert ws["book_mindmap_source"] == custom_book_map
        assert ws["has_custom_book_mindmap"] is True
        reloaded = await db.get(Material, 10)
        assert reloaded.book_mindmap_source == custom_book_map

        assert ws["mindmap_origin"] == "hybrid"
        assert ws["chapters_with_mindmap"] == 1
        assert ws["chapters_from_distillation"] == 1
        merged_src = ws["merged_mindmap_source"]
        assert "核心心智模型" in merged_src
        assert "虚拟化与隔离抽象" in merged_src
        assert "上下文切换开销" in merged_src
        assert "旧版V1概念不应选中" not in merged_src
        assert "已禁用概念不可出现" not in merged_src
        assert "我的手写inode笔记" in merged_src
        assert "写前日志崩溃恢复" not in merged_src

        by_ch = {c["id"]: c for c in ws["chapters"]}
        assert by_ch[101]["has_mindmap"] is False
        assert by_ch[101]["has_distilled_mindmap"] is True
        assert by_ch[101]["mindmap_origin"] == "distillation"
        assert by_ch[101]["mindmap_source"] is None
        assert by_ch[101]["distilled_mindmap_source"] is not None
        assert "上下文切换开销" in by_ch[101]["distilled_mindmap_source"]
        assert "前提：多任务抢占调度" in by_ch[101]["distilled_mindmap_source"]

        assert by_ch[102]["has_mindmap"] is False
        assert by_ch[102]["has_distilled_mindmap"] is False
        assert by_ch[102]["mindmap_origin"] == "outline"
        assert by_ch[102]["distilled_mindmap_source"] is None

        assert by_ch[103]["has_mindmap"] is True
        assert by_ch[103]["has_distilled_mindmap"] is True
        assert by_ch[103]["mindmap_origin"] == "custom"
        assert "我的手写inode笔记" in by_ch[103]["mindmap_source"]
        assert "写前日志崩溃恢复" in (by_ch[103]["distilled_mindmap_source"] or "")

        # Single-doc workspace uses document distillation directly
        ws_single = await get_material_workspace(db, 1, 20)
        assert ws_single["mindmap_origin"] == "distillation"
        assert ws_single["chapters_with_mindmap"] == 0
        assert ws_single["chapters_from_distillation"] == 0
        assert "前缀KV复用" in ws_single["merged_mindmap_source"]
        assert ws_single["book_mindmap_source"] == build_book_outline_mindmap("KV Cache 精讲.md", [])
        assert ws_single["has_custom_book_mindmap"] is False


def test_merge_folder_mindmaps_distillations_and_line_cap():
    m1 = SimpleNamespace(id=1, title="Agent工程 / 01-上下文.pdf", content="", book_mindmap_source=None)
    ch1 = SimpleNamespace(
        id=11,
        parent_id=None,
        order_index=0,
        title="第1章 提示编排",
        mindmap_source="mindmap\n  root((第1章 提示编排))\n    手工整理的模板规范",
    )
    ch2 = SimpleNamespace(id=12, parent_id=None, order_index=1, title="第2章 记忆压缩", mindmap_source=None)
    m2 = SimpleNamespace(
        id=2,
        title="Agent工程 / 02-工具路由.md",
        content="# 工具路由\n## 旧标题不应覆盖蒸馏",
        book_mindmap_source=None,
    )

    items = [
        {"material": m1, "chapters": [ch1, ch2], "sub_folder": "", "display_name": "01-上下文"},
        {"material": m2, "chapters": [], "sub_folder": "", "display_name": "02-工具路由"},
    ]

    # Backward-compatible 2-arg call still works identically
    legacy_mm = merge_folder_mindmaps("Agent工程", items)
    assert "手工整理的模板规范" in legacy_mm
    assert "旧标题不应覆盖蒸馏" in legacy_mm

    distills_by_mat = {
        1: {
            "chapters": {
                11: {"concepts": [{"title": "被自定义覆盖的概念"}]},
                12: {"concepts": [{"title": "滑动窗口摘要", "core_intuition": "折叠旧轮次释放高价值槽位"}]},
            },
            "document": None,
            "book": None,
        },
        2: {
            "chapters": {},
            "document": {
                "concepts": [
                    {"title": "按需懒加载工具Schema", "core_intuition": "先给目录再按需读完整参数定义"}
                ]
            },
            "book": None,
        },
    }
    folder_distill = {
        "mental_models": [
            {"name": "上下文预算治理", "mechanism": "把有限窗口优先分配给高信噪比证据"},
            {"name": "验证闭环先于行动", "mechanism": "工具调用前先明确回滚与验收边界"},
        ],
        "cross_material_themes": ["检索与压缩协同"],
        "concept_chain": ["提示编排 -> 记忆压缩 -> 工具路由"],
    }

    distilled_mm = merge_folder_mindmaps(
        "Agent工程",
        items,
        max_lines=60,
        distillations_by_material=distills_by_mat,
        folder_distillation=folder_distill,
    )
    assert "    跨资料核心脉络" in distilled_mm
    assert "      上下文预算治理" in distilled_mm
    assert "      检索与压缩协同" in distilled_mm
    assert "手工整理的模板规范" in distilled_mm
    assert "被自定义覆盖的概念" not in distilled_mm
    assert "滑动窗口摘要" in distilled_mm
    assert "按需懒加载工具Schema" in distilled_mm
    assert "旧标题不应覆盖蒸馏" not in distilled_mm
    assert len(distilled_mm.splitlines()) <= 60

    # Strict max_lines cap with many themes and files
    tight_mm = merge_folder_mindmaps(
        "Agent工程",
        items,
        max_lines=12,
        distillations_by_material=distills_by_mat,
        folder_distillation=folder_distill,
    )
    assert len(tight_mm.splitlines()) <= 12
    assert "01-上下文" in tight_mm and "02-工具路由" in tight_mm


@pytest.mark.asyncio
async def test_get_folder_mindmap_distillation_v2_and_strict_edit_protection(db_sessions):
    now = datetime(2026, 12, 29, 9, 0, 0)
    async with db_sessions.begin() as db:
        # Folder 1: fully distilled folder (chapter v2 + plain doc v2 + folder v2)
        m1 = Material(
            id=31,
            user_id=1,
            title="线性代数 / 01-向量空间.pdf",
            file_type="pdf",
            doc_role="textbook",
            content_status="extracted",
        )
        m2 = Material(
            id=32,
            user_id=1,
            title="线性代数 / 02-特征值讲义.md",
            file_type="md",
            doc_role="textbook",
            content="# 特征值\n## 原始标题",
            content_status="extracted",
        )
        # Folder 2: plain undistilled folder -> outline
        m3 = Material(
            id=33,
            user_id=1,
            title="未蒸馏专题 / 01-概论.md",
            file_type="md",
            doc_role="textbook",
            content="# 概论\n## 基础概念",
            content_status="extracted",
        )
        db.add_all([m1, m2, m3])
        await db.flush()

        ch1 = Chapter(id=301, material_id=31, title="第1章 线性无关", order_index=0, content="线性组合")
        db.add(ch1)
        await db.flush()

        db.add_all([
            MaterialDistillation(
                user_id=1,
                material_id=31,
                chapter_id=301,
                scope="chapter",
                scope_key="ch:301",
                source_hash="h301-v1",
                extractor_version="v1",
                status="auto_verified",
                summary_index="v1",
                payload_json={"concepts": [{"title": "旧版V1线性概念"}]},
                updated_at=now + timedelta(hours=1),
            ),
            MaterialDistillation(
                user_id=1,
                material_id=31,
                chapter_id=301,
                scope="chapter",
                scope_key="ch:301",
                source_hash="h301-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="v2",
                payload_json={"concepts": [{"title": "基与维数唯一性", "core_intuition": "极小生成集大小恒定"}]},
                updated_at=now,
            ),
            MaterialDistillation(
                user_id=1,
                material_id=32,
                chapter_id=None,
                scope="document",
                scope_key="doc",
                source_hash="h32-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="特征值",
                payload_json={"concepts": [{"title": "特征方向不变性", "core_intuition": "线性变换只缩放不旋转"}]},
                updated_at=now,
            ),
            MaterialDistillation(
                user_id=1,
                material_id=31,
                chapter_id=None,
                scope="folder",
                scope_key=_folder_key("线性代数"),
                source_hash="hfolder-v2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="线性代数跨篇骨架",
                payload_json={
                    "folder_path": "线性代数",
                    "mental_models": [{"name": "矩阵即线性变换", "mechanism": "列向量记录基向量去向"}],
                },
                updated_at=now,
            ),
        ])

    async with db_sessions() as db:
        # 1. Undistilled folder -> outline
        plain = await get_folder_mindmap(db, 1, "未蒸馏专题")
        assert plain["mindmap_origin"] == "outline"
        assert "基础概念" in plain["mindmap_source"]

        # 2. Distilled folder -> distillation, prefers v2 over v1, includes 跨资料核心脉络
        distilled = await get_folder_mindmap(db, 1, "线性代数")
        assert distilled["mindmap_origin"] == "distillation"
        assert distilled["is_custom_edited"] is False
        assert distilled["reorganized_by_ai"] is False
        assert "跨资料核心脉络" in distilled["mindmap_source"]
        assert "矩阵即线性变换" in distilled["mindmap_source"]
        assert "基与维数唯一性" in distilled["mindmap_source"]
        assert "旧版V1线性概念" not in distilled["mindmap_source"]
        assert "特征方向不变性" in distilled["mindmap_source"]

        # 3. User saves custom folder mindmap -> strictly protected, mindmap_origin == "custom"
        custom_src = "mindmap\n  root((线性代数))\n    我手工整理的终版导图\n      核心矩阵定理"
        saved_custom = await update_folder_mindmap(
            db,
            1,
            folder_path="线性代数",
            mindmap_source=custom_src,
        )
        assert saved_custom["is_custom_edited"] is True
        assert saved_custom["mindmap_origin"] == "custom"
        assert "我手工整理的终版导图" in saved_custom["mindmap_source"]
        assert "矩阵即线性变换" not in saved_custom["mindmap_source"]

        re_read_custom = await get_folder_mindmap(db, 1, "线性代数")
        assert re_read_custom["is_custom_edited"] is True
        assert re_read_custom["mindmap_origin"] == "custom"
        assert "我手工整理的终版导图" in re_read_custom["mindmap_source"]

        # 4. AI-reorganized folder mindmap (saved source + is_custom_edited=False) -> strictly protected!
        ai_src = "mindmap\n  root((线性代数))\n    AI主题重组主干\n      谱分解脉络"
        row = await db.get(FolderMindmap, 1)
        assert row is not None
        row.mindmap_source = ai_src
        row.is_custom_edited = False
        await db.commit()

        re_read_ai = await get_folder_mindmap(db, 1, "线性代数")
        assert re_read_ai["is_custom_edited"] is False
        assert re_read_ai["reorganized_by_ai"] is True
        assert re_read_ai["mindmap_origin"] == "ai_reorganized"
        assert "AI主题重组主干" in re_read_ai["mindmap_source"]
        assert "跨资料核心脉络" not in re_read_ai["mindmap_source"]

        # 5. Reset back to deterministic merged -> restores Distillation v2 folder mindmap cleanly
        reset_res = await update_folder_mindmap(
            db,
            1,
            folder_path="线性代数",
            reset_to_merged=True,
        )
        assert reset_res["is_custom_edited"] is False
        assert reset_res["reorganized_by_ai"] is False
        assert reset_res["mindmap_origin"] == "distillation"
        assert "跨资料核心脉络" in reset_res["mindmap_source"]
