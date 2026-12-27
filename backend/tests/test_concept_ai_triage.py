"""Tests for strict concept extraction guardrails & two-stage AI concept triage."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.agent import AgentJob
from app.models.concept import Concept, ConceptAuditEvent, ConceptSourceEvidence
from app.models.material import Material
from app.models.user import User
from app.services.concept_ai_triage_service import (
    CONCEPT_TRIAGE_AGENT,
    CONCEPT_TRIAGE_TASK,
    enqueue_concept_triage,
    run_due_concept_triages,
    triage_pending_concepts_manual,
)
from app.services.concept_graph_service import _extract_candidates, is_valid_concept_candidate
from app.utils.utc import utc_now_db


class FakeTriageProvider:
    model = "fake-triage-model"

    def __init__(self, reply_obj: dict):
        self.reply_obj = reply_obj
        self.calls: list[str] = []

    async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=2000, **kwargs):
        self.calls.append(messages[-1]["content"])
        return json.dumps(self.reply_obj, ensure_ascii=False)

    async def close(self):
        return None


def test_strict_concept_guardrails_reject_real_world_markdown_and_template_noise():
    real_noise = [
        "本次状态", "环境与版本", "练习方式", "复习原则", "缺口清单", "每组题记录",
        "本次会话", "自测记录模板", "资料范围与来源", "分类目录", "练习层级", "范围",
        "本次材料", "本次范围", "开始可选", "入门", "评测", "多轮追问", "记录缺口",
        "用变式题复测", "每次只追问一项", "questions.json", "PDF",
        "答案是否正确使用它", "是否足以回答", "检查顺序可以是",
        "一种基于原子声明的 Faithfulness 思路是", "一种常见的加权 RRF 写法为",
        "标准稠密注意力的常见表达为", "下面各模板均适用",
        "1. 模型类别与计算复杂度", "2. KV Cache、量化与上下文预算",
        "9. FastAPI、SSE、RPC 与时延", "10. 框架与工程术语的适用范围",
        "为什么必须做混合检索", "如何处理中英文语义等价", "Dense 和 BM25 量纲不同如何融合",
        "模板 A：带着问题读原书", "五维评分：每维 0～2 分，共 10 分",
        "并将这种关系用含字母的不等式表示出来",
    ]
    for item in real_noise:
        assert not is_valid_concept_candidate(item), f"Noise leaked: {item!r}"

    real_concepts = [
        "基本不等式", "不等式的概念", "实数大小的比较", "不等式的性质",
        "作差法", "混合检索", "RRF", "KV Cache", "反向传播", "上下文工程",
        "Reciprocal Rank Fusion", "CAP 定理", "条件概率", "贝叶斯定理",
    ]
    for item in real_concepts:
        assert is_valid_concept_candidate(item), f"Valid concept rejected: {item!r}"

    # Bare bold emphasis & inline code must NOT be extracted; explicit bold definitions MUST be kept
    md = """
# 混合检索

请记住：**每次只追问一项**，不要漏掉 `questions.json` 和 **PDF** 文件。

## 练习方式
- **本次状态**：待开始
- **倒数排名融合**：将多路检索结果的排名倒数加权相加的融合算法。
"""
    cands, _, _ = _extract_candidates(md)
    names = {c[0] for c in cands}
    assert "混合检索" in names
    assert "倒数排名融合" in names
    for banned in ("每次只追问一项", "questions.json", "PDF", "练习方式", "本次状态"):
        assert banned not in names


@pytest_asyncio.fixture
async def triage_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="learner1", email="l1@example.com", hashed_password="x"))
        db.add(User(id=2, username="learner2", email="l2@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_two_stage_triage_sweeps_rules_and_runs_ai_respecting_human_edits(triage_sessions):
    async with triage_sessions() as db:
        mat = Material(user_id=1, title="检索系统精讲", content="...", content_status="extracted")
        db.add(mat)
        await db.flush()

        # 1) Obvious rule noise -> Stage A 0-token reject
        c_rule_noise = Concept(user_id=1, name="单选题", name_normalized="单选题", review_status="pending")
        # 2) Subtle non-concept passing rules -> Stage B AI reject
        c_ai_noise = Concept(user_id=1, name="周三下午复盘会", name_normalized="周三下午复盘会", review_status="pending")
        # 3) Real concept -> Stage B AI confirm + backfill description
        c_real = Concept(user_id=1, name="倒数排名融合", name_normalized="倒数排名融合", review_status="pending")
        # 4) Ambiguous -> stays pending with ai_triaged_uncertain audit
        c_ambig = Concept(user_id=1, name="冷启动窗口", name_normalized="冷启动窗口", review_status="pending")
        # 5) Already human-confirmed -> MUST NOT be touched
        c_human = Concept(user_id=1, name="人工确认节点", name_normalized="人工确认节点", review_status="confirmed")
        # 6) Other user -> MUST NOT be touched
        c_other = Concept(user_id=2, name="单选题", name_normalized="单选题", review_status="pending")
        db.add_all([c_rule_noise, c_ai_noise, c_real, c_ambig, c_human, c_other])
        await db.flush()
        db.add(
            ConceptSourceEvidence(
                user_id=1,
                concept_id=c_real.id,
                source_type="material",
                source_id=mat.id,
                excerpt="倒数排名融合通过累加各路召回排名倒数实现无量纲融合。",
                review_status="pending",
            )
        )
        await db.commit()
        ids = (c_rule_noise.id, c_ai_noise.id, c_real.id, c_ambig.id, c_human.id, c_other.id)

    fake_provider = FakeTriageProvider({
        "items": [
            {"id": ids[1], "verdict": "reject", "confidence": 0.95, "reason": "应用题生活场景，不是知识点", "description": None},
            {"id": ids[2], "verdict": "keep", "confidence": 0.93, "reason": "核心检索融合算法", "description": "把多路检索结果的排名倒数相加，解决不同打分量纲不一致的问题。"},
            {"id": ids[3], "verdict": "uncertain", "confidence": 0.55, "reason": "上下文不足", "description": None},
        ]
    })

    async with triage_sessions() as db:
        res = await triage_pending_concepts_manual(db, 1, provider=fake_provider)
        assert res["status"] == "completed"
        assert res["ai_used"] is True
        assert res["rule_rejected"] == 1
        assert res["ai_confirmed"] == 1
        assert res["ai_rejected"] == 1
        assert res["uncertain"] == 1
        assert res["remaining_pending"] == 1
        # Stage A noise was NEVER sent to the LLM
        assert len(fake_provider.calls) == 1
        assert "单选题" not in fake_provider.calls[0]
        assert "倒数排名融合" in fake_provider.calls[0]

        r_rule = await db.get(Concept, ids[0])
        r_ai_rej = await db.get(Concept, ids[1])
        r_real = await db.get(Concept, ids[2])
        r_ambig = await db.get(Concept, ids[3])
        r_human = await db.get(Concept, ids[4])
        r_other = await db.get(Concept, ids[5])

        assert r_rule.review_status == "rejected"
        assert r_ai_rej.review_status == "rejected"
        assert r_real.review_status == "confirmed"
        assert "排名倒数" in (r_real.description or "")
        assert r_ambig.review_status == "pending"
        assert r_human.review_status == "confirmed"
        assert r_other.review_status == "pending"

        ev = await db.scalar(select(ConceptSourceEvidence).where(ConceptSourceEvidence.concept_id == ids[2]))
        assert ev.review_status == "confirmed"

        audits = list((await db.scalars(select(ConceptAuditEvent).where(ConceptAuditEvent.user_id == 1))).all())
        ops = {(a.concept_id, a.operation, a.actor) for a in audits}
        assert (ids[0], "ai_triaged_reject", "ai_triage_rule") in ops
        assert (ids[1], "ai_triaged_reject", "ai_triage") in ops
        assert (ids[2], "ai_triaged_confirm", "ai_triage") in ops
        assert (ids[3], "ai_triaged_uncertain", "ai_triage") in ops


@pytest.mark.asyncio
async def test_enqueue_dedupes_and_background_worker_processes_triage_job(triage_sessions, monkeypatch):
    async with triage_sessions.begin() as db:
        c_noise = Concept(user_id=1, name="questions.json", name_normalized="questions.json", review_status="pending")
        c_real = Concept(user_id=1, name="贝叶斯定理", name_normalized="贝叶斯定理", review_status="pending")
        db.add_all([c_noise, c_real])
        await db.flush()
        c_real_id = int(c_real.id)
        queued1 = await enqueue_concept_triage(db, 1, delay_seconds=0)
        queued2 = await enqueue_concept_triage(db, 1, delay_seconds=0)
        assert queued1 is True
        assert queued2 is False  # deduplicated

    fake_provider = FakeTriageProvider({
        "items": [
            {"id": c_real_id, "verdict": "keep", "confidence": 0.96, "reason": "概率论核心定理", "description": "利用先验概率与新证据更新事件发生概率的公式。"},
        ]
    })

    async def _fake_cfg(db, user_id):
        return True, "fp_test"

    async def _fake_create_provider(db=None, user_id=None, scenario=None):
        return fake_provider

    monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _fake_cfg)
    monkeypatch.setattr("app.services.concept_ai_triage_service.AIProviderFactory.create_provider", _fake_create_provider)

    processed = await run_due_concept_triages(triage_sessions, limit=2)
    assert processed == 1

    async with triage_sessions() as db:
        job = await db.scalar(select(AgentJob).where(AgentJob.agent == CONCEPT_TRIAGE_AGENT, AgentJob.task == CONCEPT_TRIAGE_TASK))
        assert job.status == "completed"
        assert job.result["rule_rejected"] == 1
        assert job.result["ai_confirmed"] == 1
        c_real = await db.get(Concept, c_real_id)
        assert c_real.review_status == "confirmed"
