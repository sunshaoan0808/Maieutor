"""Tests for the 3-Tier Clean Knowledge Graph Architecture.

Covers:
- Tier 1: Distillation v2 -> Knowledge Graph sync (chapter, document, book, user edit) with 0 extra LLM calls.
- Tier 2: Chaptered undistilled materials use saved mindmap + clean chapter outline instead of crude regex scraping.
- Tier 3: Mindmap harvesting enforces concept hygiene and strictly never resurrects rejected concepts.
- Hardened plain-document regex extraction (strips fenced code blocks, indented/YAML/JSON keys, noisy aliases).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _configure_sqlite_connection
from app.models.concept import (
    Concept,
    ConceptAlias,
    ConceptAuditEvent,
    ConceptEdge,
    ConceptLink,
    ConceptSourceEvidence,
)
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.services.concept_graph_service import (
    _extract_candidates,
    _normalize_distilled_concept_name,
    backfill_distilled_concepts_for_material,
    sync_distillation_to_concept_graph,
    sync_material_concepts,
)
from app.services.concept_service import link_concept, upsert_concept
from app.services.material_distillation_service import (
    content_hash,
    run_book_distillation,
    run_chapter_distillation,
    run_document_distillation,
    update_material_distillation_by_user,
)
from app.services.material_service import MaterialService
from app.services.mindmap_graph_service import harvest_mindmap_to_concept_graph


NOW = datetime(2026, 12, 29, 8, 0, 0, tzinfo=timezone.utc)


class _StubChatProvider:
    model = "stub-distill-v2"

    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = 0

    async def chat(self, messages=None, system_prompt=None, temperature=None, max_tokens=None, **kwargs):
        self.calls += 1
        return json.dumps(self.payload, ensure_ascii=False)

    async def close(self):
        return None


class _NoEmbeddingRag:
    _current_model = "graph-test"
    _current_base_url = "https://embedding.invalid/v1"
    _chunk_size = 256
    _chunk_overlap = 0

    def is_auto_vectorize_enabled(self, *, user_id=None):
        return False

    async def initialize(self):
        return None

    async def get_status(self, _user_id):
        return {"embedding_enabled": False}

    async def remove_material(self, _material_id, *, user_id=None):
        return None


@pytest_asyncio.fixture
async def graph_sessions(tmp_path: Path):
    db_path = tmp_path / "distill_graph_sync.sqlite3"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add_all([
            User(id=1, username="alice", email="alice@example.com", hashed_password="x", is_active=True),
            User(id=2, username="bob", email="bob@example.com", hashed_password="x", is_active=True),
        ])
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


def test_normalize_distilled_concept_name_strips_markers_extracts_aliases_and_rejects_noise():
    assert _normalize_distilled_concept_name("倒数排名融合（RRF）") == ("倒数排名融合", "RRF")
    assert _normalize_distilled_concept_name("级联流水线 (Cascading)") == ("级联流水线", "Cascading")
    assert _normalize_distilled_concept_name("范式一 · 倒数排名融合（RRF）") == ("倒数排名融合", "RRF")
    assert _normalize_distilled_concept_name("模块二：上下文工程") == ("上下文工程", None)
    assert _normalize_distilled_concept_name("第1章 注意力机制") == ("注意力机制", None)
    assert _normalize_distilled_concept_name("1. 混合检索") == ("混合检索", None)
    assert _normalize_distilled_concept_name("（一）残差连接") == ("残差连接", None)
    assert _normalize_distilled_concept_name("1.2.3 范式三 · 位置编码 (RoPE)") == ("位置编码", "RoPE")

    for bad in (
        "",
        "面试补充与自测",
        "维护已上线的 Agent",
        "构建多层感知机",
        "if",
        "单选题（共8小题）",
        "简化1",
    ):
        assert _normalize_distilled_concept_name(bad) == ("", None), f"Expected rejection for {bad!r}"


@pytest.mark.asyncio
async def test_sync_chapter_and_document_distillation_creates_confirmed_concepts_edges_and_aliases(graph_sessions):
    async with graph_sessions() as db:
        mat = Material(user_id=1, title="RAG 架构精讲", content="混合检索与重排", content_status="extracted")
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第一章 检索融合", content="正文内容", order_index=1)
        db.add(ch)
        await db.flush()

        # Pre-existing pending concept with empty description should be upgraded to confirmed + audited
        pending_hybrid = await upsert_concept(
            db, 1, "混合检索", source="material_extract", review_status="pending",
        )
        assert pending_hybrid is not None
        assert pending_hybrid.review_status == "pending"

        # Pre-existing confirmed concept with manual description MUST keep its manual description
        manual_rerank = await upsert_concept(
            db, 1, "交叉编码器重排", description="用户手写的核心解释", source="manual", review_status="confirmed",
        )
        assert manual_rerank is not None

        dist = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            chapter_id=ch.id,
            scope="chapter",
            scope_key=f"ch:{ch.id}",
            source_hash="hash_ch_1",
            extractor_version="v2",
            status="auto_verified",
            summary_index="本章讲混合检索与倒数排名融合。",
            payload_json={
                "summary_index": "本章讲混合检索与倒数排名融合。",
                "concepts": [
                    {
                        "title": "范式一 · 混合检索 (Hybrid Search)",
                        "core_intuition": "把关键词召回与向量语义召回结合起来互补短板。",
                        "quote": "混合检索同时结合 BM25 与向量检索。",
                        "requires": ["需要具备基础线性代数与统计直觉（未入图的长句子不应建点）"],
                        "supports": "兼顾字面精确匹配与语义相似召回",
                    },
                    {
                        "title": "模块二：倒数排名融合（RRF）",
                        "core_intuition": "只看名次不看原始分数，按排名倒数相加实现无量纲融合。",
                        "quote": "倒数排名融合通过累加各路召回的排名倒数融合结果。",
                        "requires": ["混合检索", "一段不会命中任何概念的散文前提描述"],
                        "supports": "避免 BM25 与余弦相似度量纲不一致",
                    },
                    {
                        "title": "3. 交叉编码器重排",
                        "core_intuition": "这段蒸馏描述不应覆盖用户手写解释。",
                        "quote": "Cross-Encoder 对候选对做精细交互打分。",
                        "requires": ["RRF"],
                        "supports": "提升 Top-K 排序精度",
                    },
                    {
                        "title": "面试补充与自测",
                        "core_intuition": "噪声标题不应入图。",
                        "quote": "自测题",
                        "requires": [],
                        "supports": "自测",
                    },
                ],
            },
        )
        db.add(dist)
        await db.flush()

        res = await sync_distillation_to_concept_graph(db, 1, dist)
        assert res["concepts_synced"] == 3
        assert res["skipped_rejected"] == 0
        # 2 prerequisite_of edges (混合检索->倒数排名融合, 倒数排名融合->交叉编码器重排) + 2 related_to chapter edges
        assert res["edges_added"] >= 4

        concepts = list((await db.scalars(select(Concept).where(Concept.user_id == 1))).all())
        by_name = {c.name: c for c in concepts}
        assert set(by_name.keys()) == {"混合检索", "倒数排名融合", "交叉编码器重排"}
        # Ensure raw requires sentences NEVER created concept rows!
        assert not any("线性代数" in n or "散文前提" in n for n in by_name)

        # Pending concept upgraded to confirmed + description backfilled + audit event logged
        assert by_name["混合检索"].review_status == "confirmed"
        assert "关键词召回" in (by_name["混合检索"].description or "")
        audit_ops = list(
            (
                await db.scalars(
                    select(ConceptAuditEvent.operation).where(
                        ConceptAuditEvent.user_id == 1,
                        ConceptAuditEvent.concept_id == by_name["混合检索"].id,
                    )
                )
            ).all()
        )
        assert "distillation_confirmed" in audit_ops

        # New concept created with source=distillation & confirmed & core_intuition
        rrf = by_name["倒数排名融合"]
        assert rrf.source == "distillation"
        assert rrf.review_status == "confirmed"
        assert "排名倒数" in (rrf.description or "")

        # Existing manual description preserved!
        assert by_name["交叉编码器重排"].description == "用户手写的核心解释"

        # Aliases extracted cleanly
        rrf_aliases = list(
            (await db.scalars(select(ConceptAlias.alias).where(ConceptAlias.concept_id == rrf.id))).all()
        )
        assert "RRF" in rrf_aliases
        hybrid_aliases = list(
            (await db.scalars(select(ConceptAlias.alias).where(ConceptAlias.concept_id == by_name["混合检索"].id))).all()
        )
        assert "Hybrid Search" in hybrid_aliases

        # Links & Evidence recorded
        links = list(
            (await db.execute(select(ConceptLink.target_type, ConceptLink.target_id).where(ConceptLink.concept_id == rrf.id))).all()
        )
        assert ("material", int(mat.id)) in links
        assert ("chapter", int(ch.id)) in links
        ev = await db.scalar(
            select(ConceptSourceEvidence).where(
                ConceptSourceEvidence.concept_id == rrf.id,
                ConceptSourceEvidence.source_type == "material",
                ConceptSourceEvidence.source_id == mat.id,
            )
        )
        assert ev is not None
        assert ev.review_status == "confirmed"
        assert abs(float(ev.confidence) - 0.90) < 1e-6

        # Verified prerequisite_of edges (including alias-matched "RRF" -> 交叉编码器重排)
        edges = list((await db.scalars(select(ConceptEdge).where(ConceptEdge.user_id == 1))).all())
        prereq_pairs = {(e.from_concept_id, e.to_concept_id) for e in edges if e.edge_type == "prerequisite_of"}
        assert (by_name["混合检索"].id, rrf.id) in prereq_pairs
        assert (rrf.id, by_name["交叉编码器重排"].id) in prereq_pairs
        related_pairs = {(e.from_concept_id, e.to_concept_id) for e in edges if e.edge_type == "related_to"}
        assert (by_name["混合检索"].id, rrf.id) in related_pairs
        assert (rrf.id, by_name["交叉编码器重排"].id) in related_pairs

        # Non-verified / reverted distillations are ignored cleanly
        draft_dist = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            scope="document",
            scope_key="doc",
            source_hash="draft_hash",
            extractor_version="v2",
            status="needs_review",
            summary_index="draft",
            payload_json={"concepts": [{"title": "未审核概念", "core_intuition": "不应同步"}]},
        )
        db.add(draft_dist)
        await db.flush()
        ignored = await sync_distillation_to_concept_graph(db, 1, draft_dist)
        assert ignored == {"concepts_synced": 0, "edges_added": 0, "skipped_rejected": 0}


@pytest.mark.asyncio
async def test_sync_book_distillation_links_concept_chain_cycle_safely(graph_sessions):
    async with graph_sessions() as db:
        mat = Material(user_id=1, title="大模型推理原理", content="全书", content_status="extracted")
        db.add(mat)
        await db.flush()

        c_attn = await upsert_concept(db, 1, "注意力机制", source="distillation", review_status="confirmed")
        c_pos = await upsert_concept(db, 1, "位置编码", source="distillation", review_status="confirmed")
        c_kv = await upsert_concept(db, 1, "KV Cache", source="distillation", review_status="confirmed")
        assert c_attn and c_pos and c_kv
        for c in (c_attn, c_pos, c_kv):
            await link_concept(db, 1, int(c.id), "material", int(mat.id))

        book_dist = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            chapter_id=None,
            scope="book",
            scope_key="book",
            source_hash="book_hash_1",
            extractor_version="v2",
            status="auto_verified",
            summary_index="全书推理主线",
            payload_json={
                "summary_index": "全书推理主线",
                "mental_models": [
                    {"name": "计算换显存权衡", "mechanism": "通过缓存历史键值避免重复计算。"},
                    {"name": "面试补充与自测", "mechanism": "噪声不应创建"},
                ],
                "concept_chain": [
                    "注意力机制 -> 位置编码 -> KV Cache",
                    "KV Cache -> 注意力机制",  # Would create a cycle -> must be blocked!
                ],
            },
        )
        db.add(book_dist)
        await db.flush()

        res = await sync_distillation_to_concept_graph(db, 1, book_dist)
        assert res["concepts_synced"] == 1  # 计算换显存权衡
        assert res["edges_added"] == 2  # 注意力机制->位置编码, 位置编码->KV Cache (cycle rejected!)

        edges = list(
            (await db.scalars(select(ConceptEdge).where(ConceptEdge.user_id == 1, ConceptEdge.edge_type == "prerequisite_of"))).all()
        )
        pairs = {(e.from_concept_id, e.to_concept_id) for e in edges}
        assert (c_attn.id, c_pos.id) in pairs
        assert (c_pos.id, c_kv.id) in pairs
        assert (c_kv.id, c_attn.id) not in pairs
        assert all(e.source == "distillation" and e.review_status == "confirmed" for e in edges)

        # Also test list-of-names concept_chain format
        c_embed = await upsert_concept(db, 1, "Token 嵌入", source="distillation", review_status="confirmed")
        assert c_embed is not None
        await link_concept(db, 1, int(c_embed.id), "material", int(mat.id))
        book_dist_list = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            chapter_id=None,
            scope="book",
            scope_key="book_list",
            source_hash="book_hash_2",
            extractor_version="v2",
            status="human_confirmed",
            summary_index="列表链测试",
            payload_json={
                "mental_models": [],
                "concept_chain": ["Token 嵌入", "注意力机制"],
            },
        )
        db.add(book_dist_list)
        await db.flush()
        res2 = await sync_distillation_to_concept_graph(db, 1, book_dist_list)
        assert res2["edges_added"] == 1


@pytest.mark.asyncio
async def test_rejected_concepts_are_never_resurrected_by_distillation_or_mindmap(graph_sessions):
    async with graph_sessions() as db:
        mat = Material(user_id=1, title="防复活测试", content="# 噪声词\n", content_status="extracted")
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第一章 滑动窗口", content="正文", order_index=1)
        db.add(ch)
        await db.flush()

        # User explicitly rejected "滑动窗口" (with alias "Sliding Window")
        rejected = Concept(
            user_id=1,
            name="滑动窗口",
            name_normalized="滑动窗口",
            description="用户标记不是重点",
            source="manual",
            review_status="rejected",
        )
        db.add(rejected)
        await db.flush()
        db.add(ConceptAlias(user_id=1, concept_id=rejected.id, alias="Sliding Window", alias_normalized="sliding window", source="manual"))
        await db.flush()
        rejected_id = int(rejected.id)

        # 1. Distillation sync tries to create both canonical name and alias -> BOTH must be skipped!
        dist = MaterialDistillation(
            user_id=1,
            material_id=mat.id,
            chapter_id=ch.id,
            scope="chapter",
            scope_key=f"ch:{ch.id}",
            source_hash="rej_hash",
            extractor_version="v2",
            status="auto_verified",
            summary_index="test",
            payload_json={
                "concepts": [
                    {"title": "滑动窗口", "core_intuition": "不应复活", "quote": "滑动窗口"},
                    {"title": "Sliding Window", "core_intuition": "通过别名也不应复活", "quote": "Sliding Window"},
                    {"title": "注意力汇聚", "core_intuition": "新概念正常同步", "quote": "注意力汇聚"},
                ]
            },
        )
        db.add(dist)
        await db.flush()
        res = await sync_distillation_to_concept_graph(db, 1, dist)
        assert res["concepts_synced"] == 1
        assert res["skipped_rejected"] == 2

        refreshed = await db.get(Concept, rejected_id)
        assert refreshed is not None
        assert refreshed.review_status == "rejected"
        assert refreshed.description == "用户标记不是重点"
        # No links or evidence attached to rejected concept
        assert await db.scalar(select(ConceptLink.id).where(ConceptLink.concept_id == rejected_id)) is None
        assert await db.scalar(select(ConceptSourceEvidence.id).where(ConceptSourceEvidence.concept_id == rejected_id)) is None

        # 2. Mindmap harvesting also NEVER resurrects rejected concepts and blocks invalid headings!
        mm_root = {
            "id": "r0",
            "label": "第1章 思维导图",
            "children": [
                {"id": "n1", "label": "滑动窗口", "detail": "试图从导图复活"},
                {"id": "n2", "label": "Sliding Window", "detail": "试图通过别名从导图复活"},
                {"id": "n3", "label": "面试补充与自测", "detail": "噪声标题"},
                {"id": "n4", "label": "维护已上线的 Agent", "detail": "任务型非概念标题"},
                {"id": "n5", "label": "因果掩码", "detail": "合法概念"},
            ],
        }
        harvest = await harvest_mindmap_to_concept_graph(
            db, user_id=1, root=mm_root, material_id=int(mat.id), chapter_id=int(ch.id),
        )
        assert harvest["concepts_touched"] == 1
        refreshed_after_mm = await db.get(Concept, rejected_id)
        assert refreshed_after_mm.review_status == "rejected"
        names = set((await db.scalars(select(Concept.name).where(Concept.user_id == 1))).all())
        assert "因果掩码" in names
        assert "面试补充与自测" not in names
        assert "维护已上线的 Agent" not in names


@pytest.mark.asyncio
async def test_e2e_distillation_runners_and_user_edit_sync_graph_with_zero_extra_llm_calls(graph_sessions):
    ch_text = (
        "零点存在性定理：若函数在闭区间 [a,b] 上连续，且两端函数值异号，开区间 (a,b) 内至少有一个零点。"
        "介值定理依赖闭区间连续性，保证函数取遍端点之间任意值。"
    )
    doc_text = (
        "倒数排名融合（RRF）将多路检索结果的排名倒数加权相加，避免 BM25 与向量相似度量纲不一致的问题。"
        "它以混合检索为前置输入，能够稳定提升召回排序质量。"
    )
    async with graph_sessions.begin() as db:
        mat_book = Material(user_id=1, title="微积分教材", content=ch_text, file_type="md", content_status="extracted")
        mat_doc = Material(user_id=1, title="单篇检索笔记", content=doc_text, file_type="md", content_status="extracted")
        db.add_all([mat_book, mat_doc])
        await db.flush()
        ch = Chapter(material_id=mat_book.id, title="第一章 零点定理", order_index=1, content=ch_text, page_start=1)
        db.add(ch)
        await db.flush()
        book_id, ch_id, doc_id = int(mat_book.id), int(ch.id), int(mat_doc.id)

    # 1. run_chapter_distillation -> 1 LLM call, concepts synced automatically!
    ch_provider = _StubChatProvider({
        "summary_index": "零点存在性定理与介值定理均依赖闭区间连续性。",
        "concepts": [
            {
                "title": "1. 零点存在性定理",
                "core_intuition": "连续曲线从负值走到正值，中途必定穿过横轴。",
                "quote": "若函数在闭区间 [a,b] 上连续，且两端函数值异号，开区间 (a,b) 内至少有一个零点。",
                "requires": [],
                "supports": "开区间内至少存在一个零点",
            },
            {
                "title": "2. 介值定理",
                "core_intuition": "连续函数不会跳过中间任何一个函数值。",
                "quote": "介值定理依赖闭区间连续性，保证函数取遍端点之间任意值。",
                "requires": ["零点存在性定理"],
                "supports": "连续函数取遍端点间任意实数",
            },
        ],
    })
    ch_res = await run_chapter_distillation(graph_sessions, 1, book_id, ch_id, now=NOW, provider_override=ch_provider)
    assert ch_res["status"] == "completed"
    assert ch_provider.calls == 1  # ZERO extra LLM calls for graph sync!

    # 2. run_document_distillation -> 1 LLM call, concepts + alias synced automatically!
    doc_provider = _StubChatProvider({
        "summary_index": "倒数排名融合用于多路检索结果融合。",
        "concepts": [
            {
                "title": "倒数排名融合（RRF）",
                "core_intuition": "用排名倒数累加代替原始分数相加，消除不同检索器的打分量纲差异。",
                "quote": "倒数排名融合（RRF）将多路检索结果的排名倒数加权相加",
                "requires": [],
                "supports": "实现多路检索无量纲稳定融合",
            }
        ],
    })
    doc_res = await run_document_distillation(
        graph_sessions, 1, doc_id, now=NOW, provider_override=doc_provider, force_worthy=True,
    )
    assert doc_res["status"] == "completed", doc_res
    assert doc_provider.calls == 1

    # 3. run_book_distillation -> syncs concept_chain into prerequisite_of edges!
    book_provider = _StubChatProvider({
        "summary_index": "全书主线",
        "mental_models": [{"name": "连续性不变量", "mechanism": "闭区间连续性保证局部性质延拓到整体区间。"}],
        "concept_chain": ["零点存在性定理 -> 介值定理 -> 连续性不变量"],
        "honest_limits": [],
    })
    book_res = await run_book_distillation(graph_sessions, 1, book_id, now=NOW, provider_override=book_provider, force=True)
    assert book_res["status"] == "completed", book_res

    async with graph_sessions() as db:
        concepts = {c.name: c for c in (await db.scalars(select(Concept).where(Concept.user_id == 1))).all()}
        assert {"零点存在性定理", "介值定理", "倒数排名融合", "连续性不变量"}.issubset(concepts.keys())
        assert concepts["倒数排名融合"].review_status == "confirmed"
        assert concepts["倒数排名融合"].source == "distillation"
        rrf_aliases = list((await db.scalars(select(ConceptAlias.alias).where(ConceptAlias.concept_id == concepts["倒数排名融合"].id))).all())
        assert "RRF" in rrf_aliases
        book_edges = list(
            (await db.scalars(select(ConceptEdge).where(ConceptEdge.user_id == 1, ConceptEdge.edge_type == "prerequisite_of"))).all()
        )
        prereq_pairs = {(e.from_concept_id, e.to_concept_id) for e in book_edges}
        assert (concepts["零点存在性定理"].id, concepts["介值定理"].id) in prereq_pairs
        assert (concepts["介值定理"].id, concepts["连续性不变量"].id) in prereq_pairs

        # 4. User edits distillation -> newly added concept syncs to graph automatically
        await update_material_distillation_by_user(
            db,
            1,
            material_id=doc_id,
            scope="document",
            concept_updates=[
                {
                    "title": "混合检索 (Hybrid Search)",
                    "core_intuition": "稀疏关键词检索与稠密语义检索并行召回。",
                    "quote": "以混合检索为前置输入",
                    "supports": "提升召回覆盖率",
                }
            ],
            now=NOW,
        )
        await db.commit()

    async with graph_sessions() as db:
        hybrid = await db.scalar(select(Concept).where(Concept.user_id == 1, Concept.name == "混合检索"))
        assert hybrid is not None
        assert hybrid.review_status == "confirmed"

    # 5. Savepoint resilience: graph sync error MUST NOT roll back completed distillation!
    ch_text_2 = "罗尔定理：若函数在闭区间连续、开区间可导且端点值相等，则开区间内至少存在一点导数为零。"
    async with graph_sessions.begin() as db:
        ch2 = Chapter(material_id=book_id, title="第二章 罗尔定理", order_index=2, content=ch_text_2, page_start=10)
        db.add(ch2)
        await db.flush()
        ch2_id = int(ch2.id)

    ch2_provider = _StubChatProvider({
        "summary_index": "罗尔定理",
        "concepts": [{
            "title": "罗尔定理",
            "core_intuition": "两端同高的光滑曲线中间必有水平切线。",
            "quote": "若函数在闭区间连续、开区间可导且端点值相等，则开区间内至少存在一点导数为零。",
            "supports": "存在水平切线点",
        }],
    })
    with patch(
        "app.services.concept_graph_service.sync_distillation_to_concept_graph",
        new=AsyncMock(side_effect=RuntimeError("simulated graph failure")),
    ):
        res_safe = await run_chapter_distillation(graph_sessions, 1, book_id, ch2_id, now=NOW, provider_override=ch2_provider)
        assert res_safe["status"] == "completed"

    async with graph_sessions() as db:
        persisted = await db.get(MaterialDistillation, int(res_safe["distillation_id"]))
        assert persisted is not None
        assert persisted.status == "auto_verified"


@pytest.mark.asyncio
async def test_sync_material_concepts_tiers_and_hardened_extract_candidates(graph_sessions):
    # A. Hardened _extract_candidates strips fenced code blocks, indented/YAML/snake_case keys, and noisy aliases
    md_with_code = """
# 梯度下降

```python
class PassportInfo:
    reservation_id: str = "abc123"
if ready:
    run_pipeline(user_id)
```

~~~json
{
  "model_name": "gpt-4",
  "max_tokens": 4096
}
~~~

    indented_var: 缩进代码块里的键值不应抽取
snake_case_key: 下划线字段不应抽取
timeout: 30 seconds
反向传播 (Backpropagation)
批量归一化 (这是一个特别长而且带有逗号，属于散文说明而不是缩写的括号内容)
注意力机制 (key=value)
"""
    cands, aliases, _ = _extract_candidates(md_with_code)
    names = {c[0] for c in cands}
    assert "梯度下降" in names
    assert "反向传播" in names
    assert ("反向传播", "Backpropagation") in aliases
    for banned in (
        "PassportInfo",
        "reservation_id",
        "model_name",
        "max_tokens",
        "indented_var",
        "snake_case_key",
        "timeout",
    ):
        assert banned not in names
    assert not any(a[0] == "批量归一化" for a in aliases)
    assert not any(a[0] == "注意力机制" for a in aliases)

    # B. Tier 2: Chaptered undistilled material uses mindmap + filtered chapter titles ONLY (NO body regex scraping!)
    async with graph_sessions() as db:
        body_with_colons = (
            "正文噪音字段：这一行冒号正文绝不能被章节书的正则刮出来。\n"
            "另一个正文伪概念：绝对不应该出现在图谱中。\n"
            "## 正文二级标题也不应被刮出\n"
        )
        book = Material(user_id=1, title="深度学习结构书", content=body_with_colons, content_status="extracted")
        db.add(book)
        await db.flush()
        db.add_all([
            Chapter(
                material_id=book.id,
                title="第1章 卷积神经网络",
                content=body_with_colons,
                order_index=1,
                mindmap_source="mindmap\n  root((卷积神经网络))\n    感受野\n    残差连接\n    课后习题\n",
            ),
            Chapter(material_id=book.id, title="第2章 循环神经网络", content=body_with_colons, order_index=2),
            Chapter(material_id=book.id, title="第3章 面试补充与自测", content=body_with_colons, order_index=3),
            Chapter(material_id=book.id, title="第4章 课后习题", content=body_with_colons, order_index=4),
        ])
        await db.flush()

        tier2_res = await sync_material_concepts(db, 1, book)
        assert tier2_res["source"] == "chapter_outline"
        assert tier2_res["pending_concepts"] >= 1

        names_t2 = set((await db.scalars(select(Concept.name).where(Concept.user_id == 1))).all())
        assert {"卷积神经网络", "感受野", "残差连接", "循环神经网络"}.issubset(names_t2)
        for banned in ("正文噪音字段", "另一个正文伪概念", "正文二级标题也不应被刮出", "面试补充与自测", "课后习题"):
            assert banned not in names_t2

        # Outline-only chapter concept is pending + source=chapter_outline
        rnn = await db.scalar(select(Concept).where(Concept.user_id == 1, Concept.name == "循环神经网络"))
        assert rnn is not None
        assert rnn.source == "chapter_outline"
        assert rnn.review_status == "pending"

        # C. Tier 1: Once active distillations exist, sync_material_concepts prefers distillation (v2 over v1)
        #    and NEVER scrapes body regex; MaterialService skips unnecessary enqueue_concept_triage!
        mat_dist = Material(
            user_id=1,
            title="已蒸馏文档",
            content="正文伪概念：如果跑了正则就会被刮出。\n",
            content_status="extracted",
        )
        db.add(mat_dist)
        await db.flush()
        db.add_all([
            MaterialDistillation(
                user_id=1,
                material_id=mat_dist.id,
                scope="document",
                scope_key="doc",
                source_hash="h1",
                extractor_version="v1",
                status="auto_verified",
                summary_index="legacy v1",
                payload_json={"concepts": [{"title": "旧版遗留概念", "core_intuition": "v1"}]},
            ),
            MaterialDistillation(
                user_id=1,
                material_id=mat_dist.id,
                scope="document",
                scope_key="doc",
                source_hash="h2",
                extractor_version="v2",
                status="auto_verified",
                summary_index="clean v2",
                payload_json={"concepts": [{"title": "上下文工程", "core_intuition": "动态组织进入模型窗口的信息"}]},
            ),
        ])
        await db.flush()

        tier1_res = await sync_material_concepts(db, 1, mat_dist)
        assert tier1_res["source"] == "distillation"
        assert tier1_res["status"] == "distillation_synced"
        assert tier1_res["created_concepts"] == 1
        assert tier1_res["pending_concepts"] == 0

        names_t1 = set((await db.scalars(select(Concept.name).where(Concept.user_id == 1))).all())
        assert "上下文工程" in names_t1
        assert "旧版遗留概念" not in names_t1  # v2 preferred over v1
        assert "正文伪概念" not in names_t1  # regex skipped completely!

        # Verify backfill_distilled_concepts_for_material is idempotent
        again = await backfill_distilled_concepts_for_material(db, 1, int(mat_dist.id))
        assert again["distillations_processed"] == 1

        # Verify MaterialService.update_material does NOT queue AI triage when synced cleanly from distillation
        await db.commit()
        with (
            patch("app.services.material_service.get_rag_service", return_value=_NoEmbeddingRag()),
            patch("app.services.concept_ai_triage_service.enqueue_concept_triage", new_callable=AsyncMock) as mock_triage,
        ):
            svc = MaterialService(db)
            await svc.update_material(int(mat_dist.id), user_id=1, content="正文伪概念二：更新后仍走蒸馏同步。\n")
            mock_triage.assert_not_awaited()
