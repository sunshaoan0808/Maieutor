"""Tests for Knowledge Graph concept hygiene v2: strict rules, extraction gating, graph auto-sweep, and uncapped Stage A triage."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, get_db
from app.main import app
from app.models.concept import Concept, ConceptAuditEvent, ConceptSourceEvidence
from app.models.material import Chapter, Material
from app.models.user import User
from app.services.concept_ai_triage_service import (
    CONCEPT_TRIAGE_SYSTEM_PROMPT,
    run_silent_concept_triage,
    sweep_invalid_pending_concepts,
    triage_pending_concepts_manual,
)
from app.services.concept_graph_service import _extract_candidates, is_valid_concept_candidate
from app.services.concept_service import (
    ChapterExtractionSource,
    ingest_structure_concepts,
    save_chapter_candidates,
)


PRODUCTION_NON_CONCEPTS = [
    # Interview / self-test / guide / outline / meta headings
    "面试补充与自测",
    "AI 学习与自测指南",
    "面试高频考点说明",
    "目录骨架",
    "工具箱与核心范式",
    "实践方法论",
    "基础篇 – 动手学深度学习",
    "基础篇",
    "前五章",
    "计算机视觉章节",
    "与序列建模章节",
    "优化总结",
    "简化1",
    "简化2",
    "简化3",
    "简化1和2的总结",
    "观察1",
    "观察2",
    "观察3",
    "案例学习",
    "质量控制与长期维护",
    "视频上线半小时内",
    # Verb-object operational / how-to task headings
    "维护已上线的 Agent",
    "构建多层感知机",
    "调用现代深度学习框架",
    "用多维数组",
    "将领域结构融入网络架构",
    "走向深度与掌握软件引擎",
    "部署生产环境",
    "搭建开发环境",
    "配置环境变量",
    "排查线上故障",
    # Standalone code keywords / URL protocols
    "if",
    "else",
    "elif",
    "for",
    "while",
    "return",
    "true",
    "false",
    "null",
    "none",
    "def",
    "class",
    "import",
    "const",
    "let",
    "var",
    "try",
    "catch",
    "https",
    "http",
    "www",
    "localhost",
    # Textbook / study-guide section headings & navigation markers
    "检验重点",
    "考核重点",
    "复习重点",
    "学习重点",
    "本章重点",
    "本节重点",
    "本章小结",
    "本节小结",
    "本模块小结",
    "阶段小结",
    "知识小结",
    "思考题",
    "复习题",
    "习题",
    "讨论题",
    "练习题",
    "问答题",
    "拓展题",
    "自测题",
    "课后题",
    "模块练习与验收",
    "练习与验收",
    "阶段验收",
    "学习验收",
    "阅读定位",
    "书籍对照",
    "原书对照",
    "章节对照",
    "教材对照",
    "下一模块",
    "上一模块",
    "下一章",
    "上一章",
    "下一节",
    "上一节",
    "本模块",
    "本章",
    "本节",
    # Declarative prose sentences / thesis claims
    "同样的模式可能会出现在图像的不同区域",
    "检测模式不需要整张图像",
    "下采样不影响模式检测",
    "最终落脚于系统化的架构设计空间",
    "卷积神经网络 从平移不变性与空间局部性原理出发构建卷积神经网络",
]

GENUINE_DOMAIN_CONCEPTS = [
    "卷积神经网络",
    "循环神经网络",
    "独热编码",
    "残差连接",
    "感受野",
    "批量归一化",
    "交叉验证",
    "自适应学习率",
    "学习率调度",
    "模型偏差",
    "过拟合",
    "共享参数",
    "局部极小值与鞍点",
    "多分支并行块",
    "反向传播",
    "梯度下降",
    "线性模型",
    "基本不等式",
    "作差法",
    "拉格朗日中值定理",
    "贝叶斯定理",
    "CAP 定理",
    "KV Cache",
    "RAG 重排",
    "Agent 记忆机制",
    "上下文工程",
    "单元测试",
    "集成测试",
    "验收测试",
    "内存管理",
    "垃圾回收",
    "面向对象编程",
    "RNN架构",
    "动态规划",
    "哈希表",
    "HTTP 协议",
    "TCP 三次握手",
]


class _FakeProvider:
    model = "fake-hygiene-model"

    def __init__(self, reply_obj: dict):
        self.reply_obj = reply_obj
        self.calls: list[str] = []

    async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=2000, **kwargs):
        self.calls.append(messages[-1]["content"])
        return json.dumps(self.reply_obj, ensure_ascii=False)

    async def close(self):
        return None


def test_is_valid_concept_candidate_rejects_all_live_production_noise():
    leaked = [item for item in PRODUCTION_NON_CONCEPTS if is_valid_concept_candidate(item)]
    assert leaked == [], f"Non-concept noise leaked through rules: {leaked}"


def test_is_valid_concept_candidate_preserves_all_genuine_domain_concepts():
    false_rejects = [item for item in GENUINE_DOMAIN_CONCEPTS if not is_valid_concept_candidate(item)]
    assert false_rejects == [], f"Genuine domain concepts were false-rejected: {false_rejects}"


def test_triage_system_prompt_contains_explicit_production_negative_examples():
    for example in (
        "面试补充与自测",
        "维护已上线的 Agent",
        "构建多层感知机",
        "调用现代深度学习框架",
        "AI 学习与自测指南",
        "检测模式不需要整张图像",
        "简化1",
        "观察2",
    ):
        assert example in CONCEPT_TRIAGE_SYSTEM_PROMPT


def test_material_markdown_extractor_blocks_v2_noise_and_keeps_domain_concepts():
    md = """
# 卷积神经网络
## 基础篇 – 动手学深度学习
### 维护已上线的 Agent
### 面试补充与自测
### 构建多层感知机
### 简化1
### 观察2
### 检测模式不需要整张图像
### if
### https
## 残差连接
**感受野**：输出特征图上每个像素对应输入图像上的区域大小。
**Agent 记忆机制**：为智能体提供短期工作记忆与长期情节记忆的结构。
"""
    candidates, _, _ = _extract_candidates(md)
    names = {name for name, _ in candidates}
    assert {"卷积神经网络", "残差连接", "感受野", "Agent 记忆机制"}.issubset(names)
    for banned in (
        "基础篇 – 动手学深度学习",
        "维护已上线的 Agent",
        "面试补充与自测",
        "构建多层感知机",
        "简化1",
        "观察2",
        "检测模式不需要整张图像",
        "if",
        "https",
    ):
        assert banned not in names


@pytest_asyncio.fixture
async def hygiene_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="learner_a", email="a@example.com", hashed_password="x"))
        db.add(User(id=2, username="learner_b", email="b@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_chapter_and_structure_extractors_enforce_concept_hygiene(hygiene_sessions):
    text = (
        "本章包含 面试补充与自测、维护已上线的 Agent、构建多层感知机、if、"
        "以及真正的概念 卷积神经网络 和 残差连接。"
    )
    async with hygiene_sessions() as db:
        mat = Material(
            user_id=1,
            title="深度学习笔记",
            content=text,
            content_hash="hash_v2",
            content_status="extracted",
        )
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第一章 卷积基础", content=text, order_index=1)
        db.add(ch)
        await db.commit()
        mid, cid = int(mat.id), int(ch.id)

    async with hygiene_sessions() as db:
        source = ChapterExtractionSource(
            chapter_id=cid,
            title="第一章 卷积基础",
            material_id=mid,
            content_hash="hash_v2",
            text=text,
        )
        stats = await save_chapter_candidates(
            db,
            1,
            source,
            {
                "concepts": [
                    {"name": "面试补充与自测", "description": "noise"},
                    {"name": "维护已上线的 Agent", "description": "noise"},
                    {"name": "if", "description": "noise"},
                    {"name": "卷积神经网络", "description": "通过卷积核提取局部空间特征的网络"},
                ],
                "edges": [],
            },
        )
        assert stats["concepts"] == 1

        ingested = await ingest_structure_concepts(
            db,
            1,
            mid,
            [
                {
                    "title": "第一章 卷积基础",
                    "key_points": ["构建多层感知机", "残差连接"],
                }
            ],
        )
        assert ingested == 1
        await db.commit()

        names = set((await db.scalars(select(Concept.name).where(Concept.user_id == 1))).all())
        assert names == {"卷积神经网络", "残差连接"}


@pytest.mark.asyncio
async def test_stage_a_sweep_exceeds_300_row_cap_in_silent_and_manual_triage(hygiene_sessions, monkeypatch):
    # 1) Silent background triage: seed 340 invalid pending rows + 2 valid pending rows
    async with hygiene_sessions.begin() as db:
        junk_rows = [
            Concept(
                user_id=1,
                name=f"简化{idx}",
                name_normalized=f"简化{idx}",
                source="material_extract",
                review_status="pending",
            )
            for idx in range(1, 341)
        ]
        valid_1 = Concept(
            user_id=1,
            name="卷积神经网络",
            name_normalized="卷积神经网络",
            source="material_extract",
            review_status="pending",
        )
        valid_2 = Concept(
            user_id=1,
            name="残差连接",
            name_normalized="残差连接",
            source="material_extract",
            review_status="pending",
        )
        # Confirmed unusual row MUST NOT be touched
        confirmed_keep = Concept(
            user_id=1,
            name="维护已上线的 Agent",
            name_normalized="维护已上线的 agent",
            source="manual",
            review_status="confirmed",
        )
        db.add_all([*junk_rows, valid_1, valid_2, confirmed_keep])
        await db.flush()
        confirmed_id = int(confirmed_keep.id)

    async def _no_cfg(db, user_id):
        return False, None

    monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _no_cfg)

    outcome = await run_silent_concept_triage(hygiene_sessions, 1)
    assert outcome["status"] == "skipped"
    assert outcome["reason"] == "no_provider"
    assert outcome["rule_rejected"] == 340

    async with hygiene_sessions() as db:
        remaining_pending = set(
            (await db.scalars(select(Concept.name).where(Concept.user_id == 1, Concept.review_status == "pending"))).all()
        )
        assert remaining_pending == {"卷积神经网络", "残差连接"}
        rejected_count = int(
            (await db.scalar(select(func.count(Concept.id)).where(Concept.user_id == 1, Concept.review_status == "rejected")))
            or 0
        )
        assert rejected_count == 340
        confirmed_row = await db.get(Concept, confirmed_id)
        assert confirmed_row is not None and confirmed_row.review_status == "confirmed"

        audit_count = int(
            (
                await db.scalar(
                    select(func.count(ConceptAuditEvent.id)).where(
                        ConceptAuditEvent.user_id == 1,
                        ConceptAuditEvent.operation == "ai_triaged_reject",
                        ConceptAuditEvent.actor == "ai_triage_rule",
                    )
                )
            )
            or 0
        )
        assert audit_count == 340

    # 2) Manual triage: seed 325 more invalid pending rows for user 2 + 1 valid pending row
    async with hygiene_sessions.begin() as db:
        junk_u2 = [
            Concept(
                user_id=2,
                name=f"观察{idx}",
                name_normalized=f"观察{idx}",
                source="material_extract",
                review_status="pending",
            )
            for idx in range(1, 326)
        ]
        valid_u2 = Concept(
            user_id=2,
            name="HTTP 协议",
            name_normalized="http 协议",
            source="material_extract",
            review_status="pending",
        )
        db.add_all([*junk_u2, valid_u2])
        await db.flush()
        u2_valid_id = int(valid_u2.id)

    fake_provider = _FakeProvider(
        {
            "items": [
                {
                    "id": u2_valid_id,
                    "verdict": "keep",
                    "confidence": 0.95,
                    "reason": "核心网络应用层协议",
                    "description": "浏览器与服务器之间传输超文本资源的无状态应用层协议。",
                }
            ]
        }
    )
    async with hygiene_sessions() as db:
        res = await triage_pending_concepts_manual(db, 2, provider=fake_provider)
        assert res["status"] == "completed"
        assert res["rule_rejected"] == 325
        assert res["ai_confirmed"] == 1
        assert res["remaining_pending"] == 0
        assert len(fake_provider.calls) == 1
        assert "观察1" not in fake_provider.calls[0]
        assert "HTTP 协议" in fake_provider.calls[0]


@pytest.mark.asyncio
async def test_sweep_invalid_pending_concepts_supports_material_scoping_and_idempotency(hygiene_sessions):
    async with hygiene_sessions() as db:
        m1 = Material(user_id=1, title="M1", content="...", content_status="extracted")
        m2 = Material(user_id=1, title="M2", content="...", content_status="extracted")
        db.add_all([m1, m2])
        await db.flush()

        c_m1_junk = Concept(user_id=1, name="目录骨架", name_normalized="目录骨架", review_status="pending")
        c_m2_junk = Concept(user_id=1, name="排查线上故障", name_normalized="排查线上故障", review_status="pending")
        c_already_rej = Concept(user_id=1, name="前五章", name_normalized="前五章", review_status="rejected")
        db.add_all([c_m1_junk, c_m2_junk, c_already_rej])
        await db.flush()
        db.add_all(
            [
                ConceptSourceEvidence(
                    user_id=1, concept_id=c_m1_junk.id, source_type="material", source_id=m1.id, excerpt="目录骨架", review_status="pending"
                ),
                ConceptSourceEvidence(
                    user_id=1, concept_id=c_m2_junk.id, source_type="material", source_id=m2.id, excerpt="排查线上故障", review_status="pending"
                ),
            ]
        )
        await db.commit()
        m1_id, c1_id, c2_id = int(m1.id), int(c_m1_junk.id), int(c_m2_junk.id)

    async with hygiene_sessions() as db:
        swept_m1 = await sweep_invalid_pending_concepts(db, 1, material_id=m1_id)
        assert swept_m1 == [c1_id]
        # Second run on m1 is idempotent (no-op)
        assert await sweep_invalid_pending_concepts(db, 1, material_id=m1_id) == []
        # m2 junk remained untouched during m1-scoped sweep
        assert (await db.get(Concept, c2_id)).review_status == "pending"

        # Global sweep cleans m2 junk and skips already-rejected rows
        swept_all = await sweep_invalid_pending_concepts(db, 1)
        assert swept_all == [c2_id]
        await db.commit()


@pytest.mark.asyncio
async def test_graph_endpoint_auto_sweeps_legacy_pending_junk_and_preserves_confirmed_and_valid():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "graph_sweep_v2.sqlite3"
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessionmaker = async_sessionmaker(engine, expire_on_commit=False)

        async def _override_get_db():
            async with sessionmaker() as session:
                try:
                    yield session
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # Register & login two users
                for uname in ("graph_owner", "graph_other"):
                    r = await client.post(
                        "/api/auth/register",
                        json={"username": uname, "email": f"{uname}@example.com", "password": "graph-pass-123"},
                    )
                    assert r.status_code == 200, r.text
                login_owner = await client.post(
                    "/api/auth/login",
                    data={"username": "graph_owner", "password": "graph-pass-123"},
                )
                assert login_owner.status_code == 200
                owner_headers = {"Authorization": f"Bearer {login_owner.json()['access_token']}"}

                # Manual creation via API must still allow custom/unusual confirmed names
                manual_resp = await client.post(
                    "/api/concepts",
                    json={"name": "维护已上线的 Agent", "description": "用户手动创建的自定义主题"},
                    headers=owner_headers,
                )
                assert manual_resp.status_code == 200, manual_resp.text
                manual_id = int(manual_resp.json()["id"])

                # Seed legacy pending junk, valid pending concepts, and another user's pending junk
                async with sessionmaker() as db:
                    owner = await db.scalar(select(User).where(User.username == "graph_owner"))
                    other = await db.scalar(select(User).where(User.username == "graph_other"))
                    owner_id, other_id = int(owner.id), int(other.id)

                    junk_names = [
                        "面试补充与自测",
                        "构建多层感知机",
                        "调用现代深度学习框架",
                        "AI 学习与自测指南",
                        "检测模式不需要整张图像",
                        "简化1",
                        "观察2",
                        "if",
                        "https",
                    ]
                    valid_pending_names = [
                        "卷积神经网络",
                        "KV Cache",
                        "单元测试",
                        "HTTP 协议",
                    ]
                    junk_objs = [
                        Concept(
                            user_id=owner_id,
                            name=n,
                            name_normalized=n.lower(),
                            source="material_extract",
                            review_status="pending",
                        )
                        for n in junk_names
                    ]
                    valid_objs = [
                        Concept(
                            user_id=owner_id,
                            name=n,
                            name_normalized=n.lower(),
                            source="material_extract",
                            review_status="pending",
                        )
                        for n in valid_pending_names
                    ]
                    other_junk = Concept(
                        user_id=other_id,
                        name="面试补充与自测",
                        name_normalized="面试补充与自测",
                        source="material_extract",
                        review_status="pending",
                    )
                    db.add_all([*junk_objs, *valid_objs, other_junk])
                    await db.flush()
                    # Attach pending evidence to one junk concept to ensure evidence is also rejected
                    db.add(
                        ConceptSourceEvidence(
                            user_id=owner_id,
                            concept_id=junk_objs[0].id,
                            source_type="material",
                            source_id=1,
                            excerpt="## 面试补充与自测",
                            review_status="pending",
                        )
                    )
                    junk_first_id = int(junk_objs[0].id)
                    other_junk_id = int(other_junk.id)
                    await db.commit()

                # First GET /api/concepts/graph triggers zero-token Stage A sweep & returns clean graph
                resp = await client.get("/api/concepts/graph", headers=owner_headers)
                assert resp.status_code == 200, resp.text
                body = resp.json()
                node_names = {node["name"] for node in body["nodes"]}

                # All legacy pending junk vanished immediately
                for junk in junk_names:
                    assert junk not in node_names

                # Manually confirmed unusual concept + all valid pending concepts preserved
                assert "维护已上线的 Agent" in node_names
                for good in valid_pending_names:
                    assert good in node_names

                # Verify persistence, evidence status, audit events, and tenant isolation in DB
                async with sessionmaker() as db:
                    confirmed_row = await db.get(Concept, manual_id)
                    assert confirmed_row is not None and confirmed_row.review_status == "confirmed"

                    swept_row = await db.get(Concept, junk_first_id)
                    assert swept_row is not None and swept_row.review_status == "rejected"

                    ev = await db.scalar(
                        select(ConceptSourceEvidence).where(ConceptSourceEvidence.concept_id == junk_first_id)
                    )
                    assert ev is not None and ev.review_status == "rejected"

                    audits = list(
                        (
                            await db.scalars(
                                select(ConceptAuditEvent).where(
                                    ConceptAuditEvent.user_id == owner_id,
                                    ConceptAuditEvent.operation == "ai_triaged_reject",
                                    ConceptAuditEvent.actor == "ai_triage_rule",
                                )
                            )
                        ).all()
                    )
                    assert len(audits) == len(junk_names)

                    # Other user's row must remain untouched
                    other_row = await db.get(Concept, other_junk_id)
                    assert other_row is not None and other_row.review_status == "pending"

                # Second GET /api/concepts/graph is a no-op sweep and returns identical clean nodes
                resp2 = await client.get("/api/concepts/graph", headers=owner_headers)
                assert resp2.status_code == 200
                assert {node["name"] for node in resp2.json()["nodes"]} == node_names
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()
