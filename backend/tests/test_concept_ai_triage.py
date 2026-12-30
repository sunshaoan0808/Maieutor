"""Tests for strict concept extraction guardrails & two-stage AI concept triage."""
from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, get_db
from app.main import app
from app.models.agent import AgentJob
from app.models.concept import Concept, ConceptAuditEvent, ConceptSourceEvidence
from app.models.material import Material
from app.models.user import User
from app.services.concept_ai_triage_service import (
    CONCEPT_TRIAGE_AGENT,
    CONCEPT_TRIAGE_TASK,
    cancel_concept_triage,
    enqueue_concept_triage,
    get_concept_triage_status,
    run_due_concept_triages,
    start_background_concept_triage,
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
        return "fp_test", utc_now_db()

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


class _DynamicBatchTriageProvider:
    model = "fake-batch-triage"

    def __init__(self, *, on_batch_start=None, on_batch_done=None):
        self.calls: list[list[int]] = []
        self.on_batch_start = on_batch_start
        self.on_batch_done = on_batch_done

    async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=2000, **kwargs):
        import re

        content = messages[-1]["content"]
        ids = [int(m) for m in re.findall(r"- id=(\d+)\b", content)]
        batch_idx = len(self.calls) + 1
        self.calls.append(ids)
        if self.on_batch_start is not None:
            await self.on_batch_start(batch_idx, ids)
        items = []
        for idx, cid in enumerate(ids):
            if idx % 3 == 0:
                items.append({
                    "id": cid,
                    "verdict": "keep",
                    "confidence": 0.94,
                    "reason": "核心知识点",
                    "description": f"知识点 {cid} 的通俗释义。",
                })
            elif idx % 3 == 1:
                items.append({
                    "id": cid,
                    "verdict": "reject",
                    "confidence": 0.91,
                    "reason": "非独立知识点",
                    "description": None,
                })
            else:
                items.append({
                    "id": cid,
                    "verdict": "uncertain",
                    "confidence": 0.52,
                    "reason": "边界模糊",
                    "description": None,
                })
        if self.on_batch_done is not None:
            await self.on_batch_done(batch_idx, ids)
        return json.dumps({"items": items}, ensure_ascii=False)

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_background_triage_start_idempotent_live_progress_and_status_api(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "bg_triage_api.sqlite3"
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

        wakeups: list[str] = []
        monkeypatch.setattr(
            "app.services.coach_idle_digest_worker.trigger_idle_digest_wakeup",
            lambda reason="wakeup": wakeups.append(str(reason)) or True,
        )

        async def _fake_cfg(db, user_id):
            return "fp_bg_test", utc_now_db()

        monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _fake_cfg)

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                reg = await client.post(
                    "/api/auth/register",
                    json={"username": "bg_triage_user", "email": "bg@example.com", "password": "bg-password-123"},
                )
                assert reg.status_code == 200, reg.text
                login = await client.post(
                    "/api/auth/login",
                    data={"username": "bg_triage_user", "password": "bg-password-123"},
                )
                assert login.status_code == 200
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

                # Seed 3 rule-noise items + 40 valid pending concepts (2 batches at size 35)
                async with sessionmaker.begin() as db:
                    user = await db.scalar(select(User).where(User.username == "bg_triage_user"))
                    uid = int(user.id)
                    noise_names = ["检验重点", "本章小结", "模块练习与验收"]
                    for n in noise_names:
                        db.add(Concept(user_id=uid, name=n, name_normalized=n, review_status="pending"))
                    for i in range(1, 41):
                        name = f"核心算法概念{i}"
                        db.add(Concept(user_id=uid, name=name, name_normalized=name, review_status="pending"))

                # Initial status is idle with live remaining_pending
                st0 = await client.get("/api/concepts/ai-triage/status", headers=headers)
                assert st0.status_code == 200, st0.text
                b0 = st0.json()
                assert b0["status"] == "idle"
                assert b0["phase"] == "idle"
                assert b0["remaining_pending"] == 43
                assert b0["estimated_seconds_remaining"] is None

                # Start persistent background triage -> Stage A runs immediately, AgentJob queued
                st_start = await client.post("/api/concepts/ai-triage/start", json={}, headers=headers)
                assert st_start.status_code == 200, st_start.text
                bs = st_start.json()
                assert bs["status"] == "queued"
                assert bs["phase"] == "queued"
                assert bs["job_id"]
                assert bs["rule_rejected"] == 3
                assert bs["total_ai_targets"] == 40
                assert bs["total_pending_initial"] == 43
                assert bs["total_batches"] == 2
                assert bs["completed_batches"] == 0
                assert bs["remaining_pending"] == 40
                assert bs["estimated_seconds_remaining"] >= 5
                assert wakeups == ["concept_triage_manual"]

                # Calling /start again while queued is idempotent (same job_id, no duplicate row)
                st_start2 = await client.post("/api/concepts/ai-triage/start", json={}, headers=headers)
                assert st_start2.status_code == 200
                assert st_start2.json()["job_id"] == bs["job_id"]
                async with sessionmaker() as db:
                    jobs = list(
                        (
                            await db.scalars(
                                select(AgentJob).where(
                                    AgentJob.user_id == uid,
                                    AgentJob.agent == CONCEPT_TRIAGE_AGENT,
                                    AgentJob.task == CONCEPT_TRIAGE_TASK,
                                )
                            )
                        ).all()
                    )
                    assert len(jobs) == 1

                # Inspect live mid-run progress + lease renewal right before batch 2 starts
                mid_run_snapshots: list[dict] = []
                lease_snapshots: list = []

                async def _on_batch_start(batch_idx: int, ids: list[int]):
                    if batch_idx == 2:
                        r_mid = await client.get("/api/concepts/ai-triage/status", headers=headers)
                        assert r_mid.status_code == 200
                        mid_run_snapshots.append(r_mid.json())
                        async with sessionmaker() as db:
                            j = await db.get(AgentJob, bs["job_id"])
                            lease_snapshots.append(j.lease_expires_at)

                provider = _DynamicBatchTriageProvider(on_batch_start=_on_batch_start)

                async def _fake_create_provider(db=None, user_id=None, scenario=None):
                    return provider

                monkeypatch.setattr(
                    "app.services.concept_ai_triage_service.AIProviderFactory.create_provider",
                    _fake_create_provider,
                )

                processed = await run_due_concept_triages(sessionmaker, limit=2)
                assert processed == 1
                assert len(provider.calls) == 2
                assert len(provider.calls[0]) == 35
                assert len(provider.calls[1]) == 5

                # Verify mid-run status accurately reported batch 1 progress before batch 2 ran
                assert len(mid_run_snapshots) == 1
                mid = mid_run_snapshots[0]
                assert mid["status"] == "running"
                assert mid["phase"] == "ai_review"
                assert mid["completed_batches"] == 1
                assert mid["total_batches"] == 2
                assert mid["processed_ai"] == 35
                assert mid["rule_rejected"] == 3
                assert 1 <= mid["percent"] <= 99
                assert mid["estimated_seconds_remaining"] >= 2
                assert lease_snapshots[0] is not None

                # Post-completion status survives browser refresh / reconnect
                st_done = await client.get("/api/concepts/ai-triage/status", headers=headers)
                assert st_done.status_code == 200
                bd = st_done.json()
                assert bd["status"] == "completed"
                assert bd["phase"] == "completed"
                assert bd["percent"] == 100
                assert bd["rule_rejected"] == 3
                assert bd["total_ai_targets"] == 40
                assert bd["processed_ai"] == 40
                assert bd["completed_batches"] == 2
                assert bd["total_batches"] == 2
                assert bd["ai_confirmed"] + bd["ai_rejected"] + bd["uncertain"] == 40
                assert bd["remaining_pending"] == bd["uncertain"]
                assert bd["estimated_seconds_remaining"] == 0
                assert bd["started_at"] is not None
                assert bd["finished_at"] is not None
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()


@pytest.mark.asyncio
async def test_background_triage_cancel_queued_and_inflight_preserves_cancelled_status(triage_sessions, monkeypatch):
    async def _fake_cfg(db, user_id):
        return "fp_cancel_test", utc_now_db()

    monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _fake_cfg)

    # 1) Cancel a queued job before worker picks it up
    async with triage_sessions.begin() as db:
        db.add(Concept(user_id=1, name="思考题", name_normalized="思考题", review_status="pending"))
        db.add(Concept(user_id=1, name="梯度裁剪", name_normalized="梯度裁剪", review_status="pending"))

    async with triage_sessions.begin() as db:
        started = await start_background_concept_triage(db, 1)
        assert started["status"] == "queued"
        assert started["rule_rejected"] == 1

    async with triage_sessions.begin() as db:
        cancelled_q = await cancel_concept_triage(db, 1)
        assert cancelled_q["status"] == "cancelled"
        assert cancelled_q["phase"] == "cancelled"
        assert cancelled_q["rule_rejected"] == 1
        assert cancelled_q["finished_at"] is not None

    # Worker should pick up 0 due jobs because it was cancelled
    assert await run_due_concept_triages(triage_sessions, limit=2) == 0

    # 2) Cancel an in-flight multi-batch job after batch 1 completes -> batch 2 MUST NOT run
    #    and run_due_concept_triages MUST keep status="cancelled" (not overwrite with "completed")
    async with triage_sessions.begin() as db:
        for i in range(1, 45):
            name = f"可取消概念{i}"
            db.add(Concept(user_id=2, name=name, name_normalized=name, review_status="pending"))

    async with triage_sessions.begin() as db:
        started_u2 = await start_background_concept_triage(db, 2)
        assert started_u2["status"] == "queued"
        assert started_u2["total_batches"] == 2
        job_u2_id = started_u2["job_id"]

    async def _cancel_after_batch_one(batch_idx: int, ids: list[int]):
        if batch_idx == 1:
            # Simulate user clicking Cancel while batch 1 is finishing
            async with triage_sessions.begin() as cdb:
                res = await cancel_concept_triage(cdb, 2)
                assert res["status"] == "cancelled"

    provider = _DynamicBatchTriageProvider(on_batch_done=_cancel_after_batch_one)

    async def _fake_create_provider(db=None, user_id=None, scenario=None):
        return provider

    monkeypatch.setattr(
        "app.services.concept_ai_triage_service.AIProviderFactory.create_provider",
        _fake_create_provider,
    )

    processed = await run_due_concept_triages(triage_sessions, limit=2)
    assert processed == 1
    # Only batch 1 ran; batch 2 was skipped cleanly due to cancellation
    assert len(provider.calls) == 1

    async with triage_sessions() as db:
        job = await db.get(AgentJob, job_u2_id)
        assert job is not None
        assert job.status == "cancelled"
        assert job.result["status"] == "cancelled"
        assert job.result["phase"] == "cancelled"
        assert job.result["completed_batches"] == 1
        assert job.result["processed_ai"] == 35
        st = await get_concept_triage_status(db, 2)
        assert st["status"] == "cancelled"
        assert st["completed_batches"] == 1
        assert st["processed_ai"] == 35


@pytest.mark.asyncio
async def test_background_triage_cancel_endpoint_and_no_provider_rule_only(monkeypatch):
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "bg_triage_cancel_api.sqlite3"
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

        monkeypatch.setattr(
            "app.services.coach_idle_digest_worker.trigger_idle_digest_wakeup",
            lambda reason="wakeup": True,
        )

        app.dependency_overrides[get_db] = _override_get_db
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                await client.post(
                    "/api/auth/register",
                    json={"username": "cancel_api_u", "email": "cancel@example.com", "password": "bg-password-123"},
                )
                login = await client.post(
                    "/api/auth/login",
                    data={"username": "cancel_api_u", "password": "bg-password-123"},
                )
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

                async with sessionmaker.begin() as db:
                    user = await db.scalar(select(User).where(User.username == "cancel_api_u"))
                    uid = int(user.id)
                    db.add(Concept(user_id=uid, name="阅读定位", name_normalized="阅读定位", review_status="pending"))
                    db.add(Concept(user_id=uid, name="验收测试", name_normalized="验收测试", review_status="pending"))

                # Without AI config -> rule_only immediately, sweeps 阅读定位, keeps 验收测试
                async def _no_cfg(db, user_id):
                    return None, None

                monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _no_cfg)
                r_ro = await client.post("/api/concepts/ai-triage/start", json={}, headers=headers)
                assert r_ro.status_code == 200
                bro = r_ro.json()
                assert bro["status"] == "rule_only"
                assert bro["phase"] == "rule_only"
                assert bro["percent"] == 100
                assert bro["rule_rejected"] == 1
                assert bro["remaining_pending"] == 1
                assert "暂未配置可用 AI 模型" in (bro["message"] or "")

                # Now enable config, start, and cancel via POST /api/concepts/ai-triage/cancel
                async def _has_cfg(db, user_id):
                    return "fp_ok", utc_now_db()

                monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _has_cfg)
                r_q = await client.post("/api/concepts/ai-triage/start", json={}, headers=headers)
                assert r_q.status_code == 200
                assert r_q.json()["status"] == "queued"

                r_c = await client.post("/api/concepts/ai-triage/cancel", headers=headers)
                assert r_c.status_code == 200
                bc = r_c.json()
                assert bc["status"] == "cancelled"
                assert bc["phase"] == "cancelled"
                assert bc["remaining_pending"] == 1
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()


@pytest.mark.asyncio
async def test_phase2_timeout_persists_string_fingerprint_and_passes_config_updated_at(
    triage_sessions,
    monkeypatch,
):
    """Regression: get_active_ai_config_state returns (fingerprint, updated_at).

    Previously mis-unpacking it placed a datetime in cfg_fp, which crashed JSON
    serialization on AgentJob.result with StatementError on Phase 2 TimeoutError
    and left the concept_triage job stranded in status='running'.
    """
    cfg_updated_at = utc_now_db() - timedelta(minutes=5)

    async def _real_shape_cfg(db, user_id):
        return "fp_real_hex_1234", cfg_updated_at

    backoff_calls: list[dict] = []

    async def _spy_backoff(db, user_id, *, agent, now, config_fingerprint=None, config_updated_at=None):
        backoff_calls.append({
            "agent": agent,
            "config_fingerprint": config_fingerprint,
            "config_updated_at": config_updated_at,
        })
        return False

    class _TimeoutProvider:
        async def chat(self, *args, **kwargs):
            raise asyncio.TimeoutError("simulated cloud reasoning timeout")

        async def close(self):
            return None

    async def _fake_create_provider(db=None, user_id=None, scenario=None):
        return _TimeoutProvider()

    monkeypatch.setattr("app.services.concept_ai_triage_service.get_active_ai_config_state", _real_shape_cfg)
    monkeypatch.setattr("app.services.concept_ai_triage_service.is_silent_agent_in_backoff", _spy_backoff)
    monkeypatch.setattr("app.services.concept_ai_triage_service.AIProviderFactory.create_provider", _fake_create_provider)

    async with triage_sessions.begin() as db:
        db.add(Concept(user_id=1, name="傅里叶变换", name_normalized="傅里叶变换", review_status="pending"))
        await db.flush()
        enqueued = await enqueue_concept_triage(db, 1, delay_seconds=0)
        assert enqueued is True
        job = await db.scalar(
            select(AgentJob)
            .where(AgentJob.user_id == 1, AgentJob.agent == CONCEPT_TRIAGE_AGENT)
            .order_by(AgentJob.created_at.desc())
            .limit(1)
        )
        assert job is not None
        job_id = str(job.id)

    processed = await run_due_concept_triages(triage_sessions, limit=2)
    assert processed == 1
    assert len(backoff_calls) == 1
    assert backoff_calls[0]["config_fingerprint"] == "fp_real_hex_1234"
    assert backoff_calls[0]["config_updated_at"] == cfg_updated_at

    async with triage_sessions() as db:
        saved = await db.get(AgentJob, job_id)
        assert saved is not None
        assert saved.status == "failed"
        assert saved.finished_at is not None
        assert isinstance(saved.result, dict)
        assert saved.result.get("provider_fingerprint") == "fp_real_hex_1234"
        assert isinstance(saved.result.get("provider_fingerprint"), str)
        assert saved.result.get("error") == "TimeoutError"
