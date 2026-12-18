"""Regression tests for silent background AI pipeline hardening (P1-1 through P2-2)."""
from __future__ import annotations

import asyncio
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.openai_provider import OpenAIProvider
from app.ai.structured import IncompleteResponse, structured_text_call
from app.config import settings
from app.database import Base
from app.models.agent import AgentJob
from app.models.ai_settings import AIProviderSetting
from app.models.anki import AnkiCard
from app.models.coach import CoachPreference
from app.models.concept import Concept, ConceptEdge
from app.models.learner_model import UserConceptState
from app.models.material import Material
from app.models.memory import MemoryCompactionProposal, UserMemory
from app.models.note import Note
from app.models.user import User
from app.schemas.understanding import CandidateBatch
from app.services.agent_budget_service import get_agent_kernel_daily_budget
from app.services.agent_job_recovery_service import recover_expired_agent_kernel_jobs
from app.services.background_runner import drain_background_runners, review_auto_tag_runner
from app.services.cross_domain_transfer_service import find_cross_domain_transfer_bridges
from app.services.hypothesis_service import SYSTEM_PROMPT as UNDERSTANDING_SYSTEM_PROMPT
from app.services.memory_compaction_service import scan_memory_compaction
from app.services.note_diagnosis_service import (
    NIGHTLY_NOTE_DIAGNOSIS_CAP,
    _claim_diagnosis,
    local_night_window_key,
)
from app.services import review_auto_tag_service
from app.services.silent_ai_policy import (
    classify_silent_ai_failure,
    get_active_ai_config_state,
    is_silent_agent_in_backoff,
    silent_output_budget,
)
from app.services.understanding_runtime import JobMeter, _fit_understanding_discovery_payload
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db


async def _make_session_factory():
    tmp = tempfile.TemporaryDirectory()
    db_path = Path(tmp.name) / "hardening.sqlite"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(
            id=1,
            username="hardening_user",
            email="hardening@example.com",
            hashed_password="hash",
            is_active=True,
        ))
        db.add(CoachPreference(
            user_id=1,
            enabled=True,
            silent_reflection_enabled=True,
            cross_domain_transfer_enabled=True,
            memory_compaction_mode="semi_auto",
            time_zone="Asia/Shanghai",
            sleep_consolidation_enabled=True,
        ))
        await db.commit()
    return tmp, engine, factory


@pytest.mark.asyncio
async def test_p11_compaction_releases_lock_during_llm_and_skips_stale_edit():
    tmp, engine, factory = await _make_session_factory()
    now = datetime(2026, 12, 18, 12, 0, 0)
    try:
        async with factory() as db:
            m1 = UserMemory(
                user_id=1,
                category="preference",
                memory_key="diagram_style_ch2",
                memory_value="学习第二章时希望用流程图梳理关键步骤",
                status="active",
                review_status="confirmed",
                is_locked=0,
                confidence=0.9,
                created_at=now - timedelta(hours=2),
                updated_at=now - timedelta(hours=2),
                last_seen_at=now - timedelta(hours=2),
            )
            m2 = UserMemory(
                user_id=1,
                category="preference",
                memory_key="visual_notes_ch3",
                memory_value="看第三章内容时也习惯先画结构示意图再深入推导",
                status="active",
                review_status="confirmed",
                is_locked=0,
                confidence=0.9,
                created_at=now - timedelta(hours=1),
                updated_at=now - timedelta(hours=1),
                last_seen_at=now - timedelta(hours=1),
            )
            db.add_all([m1, m2])
            await db.commit()
            id1, id2 = int(m1.id), int(m2.id)

        started = asyncio.Event()
        release = asyncio.Event()

        class SlowCompactionProvider:
            model = "mock-compaction"
            max_output_tokens = 4096

            async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None):
                started.set()
                await release.wait()
                return json.dumps({
                    "groups": [{
                        "source_ids": [id1, id2],
                        "compaction_type": "abstract",
                        "generalized_scope": "global",
                        "proposed_value": "学习各章节时都偏好先用流程图和结构示意图梳理框架再深入推导",
                        "narrow_value": "学习第二章时希望用流程图梳理关键步骤",
                        "title": "提炼通用图示偏好",
                        "reason": "跨章节通用的图示学习习惯",
                        "confidence": 0.92,
                        "risk_level": "low",
                        "has_true_conflict": False,
                    }]
                }, ensure_ascii=False)

        async def run_scan():
            async with factory() as db:
                res = await scan_memory_compaction(
                    db, 1, now=now, use_llm=True, provider=SlowCompactionProvider(),
                    release_db_during_llm=True,
                )
                await db.commit()
                return res

        scan_task = asyncio.create_task(run_scan())
        await asyncio.wait_for(started.wait(), timeout=2.0)

        # While LLM call is blocked, a concurrent writer MUST NOT block on lock_user_mutation or SQLite write lock.
        async def concurrent_user_edit():
            async with factory() as db2:
                await lock_user_mutation(db2, 1)
                row = await db2.get(UserMemory, id1)
                row.memory_value = "用户刚刚手动改写了这条记忆，保留第二章限定条件"
                row.updated_at = now
                await db2.commit()

        await asyncio.wait_for(concurrent_user_edit(), timeout=1.5)

        release.set()
        result = await asyncio.wait_for(scan_task, timeout=3.0)
        assert result["auto_merged_groups"] == 0
        assert result["pending_proposals"] == 0

        async with factory() as db:
            row1 = await db.get(UserMemory, id1)
            assert row1.memory_value == "用户刚刚手动改写了这条记忆，保留第二章限定条件"
            proposals = list((await db.scalars(select(MemoryCompactionProposal))).all())
            assert proposals == []
    finally:
        await engine.dispose()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_p11_cross_domain_transfer_releases_lock_during_llm():
    tmp, engine, factory = await _make_session_factory()
    now = datetime(2026, 12, 18, 12, 0, 0)
    try:
        async with factory() as db:
            src = Concept(
                user_id=1,
                name="恒温器调节",
                name_normalized="恒温器调节",
                description="通过传感器检测室温与设定值偏差并反向开关加热器",
                review_status="confirmed",
                created_at=now - timedelta(days=10),
            )
            tgt = Concept(
                user_id=1,
                name="TCP拥塞控制",
                name_normalized="tcp拥塞控制",
                description="根据丢包或RTT升高反向缩小发送窗口以维持网络稳定",
                review_status="confirmed",
                created_at=now - timedelta(days=1),
            )
            db.add_all([src, tgt])
            await db.flush()
            db.add(UserConceptState(
                user_id=1,
                concept_id=src.id,
                mastery_estimate=85.0,
                attempt_count=3,
                correct_count=3,
                hint_count=0,
                model_version="v1",
                last_evidence_at=now - timedelta(days=5),
            ))
            await db.commit()
            src_id, tgt_id = int(src.id), int(tgt.id)

        started = asyncio.Event()
        release = asyncio.Event()

        class SlowTransferProvider:
            model = "mock-transfer"
            max_output_tokens = 4096

            def __init__(self):
                self.calls = 0

            async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None):
                self.calls += 1
                if self.calls == 1:
                    started.set()
                    await release.wait()
                    return json.dumps({
                        "items": [
                            {
                                "id": src_id,
                                "domain_tag": "控制论",
                                "structural_archetype": "feedback_loop",
                                "mechanism_abstract": "监测输出与目标之间的偏差信号并反向调节输入速率以维持稳态",
                            },
                            {
                                "id": tgt_id,
                                "domain_tag": "计算机网络",
                                "structural_archetype": "feedback_loop",
                                "mechanism_abstract": "感知网络拥塞反馈信号并动态收缩发送窗口以避免链路过载崩溃",
                            },
                        ]
                    }, ensure_ascii=False)
                return json.dumps({
                    "is_isomorphic": True,
                    "shared_mechanism": "二者都通过持续观测输出偏差并反向调节控制量来维持系统稳态",
                    "key_difference": "恒温器面对单一物理热惯性，而TCP拥塞控制需在多节点竞争的异步网络中探测带宽上限",
                    "confidence": 0.9,
                }, ensure_ascii=False)

        async def run_transfer():
            async with factory() as db:
                bridges = await find_cross_domain_transfer_bridges(
                    db, 1, now=now, allow_llm=True, persist_edges=True,
                    provider=SlowTransferProvider(), release_db_during_llm=True,
                )
                await db.commit()
                return bridges

        transfer_task = asyncio.create_task(run_transfer())
        await asyncio.wait_for(started.wait(), timeout=2.0)

        # Concurrent writer must acquire user mutation lock immediately while transfer LLM runs.
        async def concurrent_writer():
            async with factory() as db2:
                await lock_user_mutation(db2, 1)
                db2.add(Note(user_id=1, title="并行笔记", content="不应被跨学科迁移写锁阻塞"))
                await db2.commit()

        await asyncio.wait_for(concurrent_writer(), timeout=1.5)

        release.set()
        bridges = await asyncio.wait_for(transfer_task, timeout=3.0)
        assert len(bridges) == 1
        assert bridges[0]["source_concept_id"] == src_id
        assert bridges[0]["target_concept_id"] == tgt_id

        async with factory() as db:
            edges = list((await db.scalars(select(ConceptEdge))).all())
            assert len(edges) == 1
            refreshed_src = await db.get(Concept, src_id)
            assert refreshed_src.structural_archetype == "feedback_loop"
    finally:
        await engine.dispose()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_p12_silent_ai_policy_budget_classification_and_openai_reasoning_effort():
    assert classify_silent_ai_failure(ValueError("message_too_long")) == ("ValueError", "ValueError:message_too_long")
    assert classify_silent_ai_failure(ValueError("arbitrary untrusted prompt text")) == ("ValueError", "ValueError")
    assert classify_silent_ai_failure(IncompleteResponse("max_output_tokens")) == ("IncompleteResponse", "IncompleteResponse")
    assert classify_silent_ai_failure(asyncio.TimeoutError()) == ("TimeoutError", "TimeoutError")

    # Thinking model gets reasoning headroom + low effort, bounded by provider ceiling.
    thinking_provider = SimpleNamespace(model="deepseek-flash", api_protocol="chat_completions", max_output_tokens=8192)
    assert silent_output_budget(thinking_provider, 800, reasoning_max_tokens=2400) == (2400, "low")

    capped_provider = SimpleNamespace(model="deepseek-flash", api_protocol="chat_completions", max_output_tokens=1200)
    assert silent_output_budget(capped_provider, 800, reasoning_max_tokens=2400) == (1200, "low")

    # Non-thinking chat_completions model (even gpt-6.1-sol) is NOT hardcoded as reasoning_effort="low".
    plain_chat = SimpleNamespace(model="gpt-6.1-sol", api_protocol="chat_completions", max_output_tokens=4096)
    assert silent_output_budget(plain_chat, 800, reasoning_max_tokens=2400) == (900, None)

    # Responses protocol gets generous output headroom without forcing unsupported reasoning_effort.
    responses_provider = SimpleNamespace(model="gpt-6.1-sol", api_protocol="responses", max_output_tokens=4096)
    assert silent_output_budget(responses_provider, 800, reasoning_max_tokens=2400) == (2400, None)

    # OpenAIProvider structured path forwards reasoning_effort into request payload.
    captured_payload: dict = {}

    class FakeCompletions:
        async def create(self, **kwargs):
            captured_payload.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'), finish_reason="stop")],
                usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    provider = OpenAIProvider(api_key="test-key", base_url="https://example.com/v1", model="o3-mini")
    provider.client = fake_client
    text = await structured_text_call(
        provider,
        messages=[{"role": "user", "content": "hi"}],
        system_prompt="return json",
        temperature=0.1,
        reasoning_effort="low",
    )
    assert text == '{"ok": true}'
    assert captured_payload.get("reasoning_effort") == "low"


@pytest.mark.asyncio
async def test_p12_consecutive_failure_backoff_resets_when_ai_config_changes():
    tmp, engine, factory = await _make_session_factory()
    now = datetime(2026, 12, 18, 12, 0, 0)
    try:
        async with factory() as db:
            setting = AIProviderSetting(
                user_id=1,
                provider_name="openai",
                display_name="OpenAI",
                api_key="sk-test",
                base_url="https://api.example.com/v1",
                model="deepseek-flash",
                is_active=True,
                updated_at=now - timedelta(hours=6),
            )
            db.add(setting)
            await db.commit()

            fp, updated_at = await get_active_ai_config_state(db, 1)
            assert fp is not None
            assert await is_silent_agent_in_backoff(
                db, 1, agent="proactive_ai", now=now, config_fingerprint=fp, config_updated_at=updated_at,
            ) is False

            # Add 1 failure -> still not in backoff.
            db.add(AgentJob(
                id="fail_1",
                user_id=1,
                agent="proactive_ai",
                task="judge",
                status="failed",
                started_at=now - timedelta(hours=2),
                result={"failure": "ValueError", "failure_code": "ValueError:message_too_long", "provider_fingerprint": fp},
            ))
            await db.commit()
            assert await is_silent_agent_in_backoff(
                db, 1, agent="proactive_ai", now=now, config_fingerprint=fp, config_updated_at=updated_at,
            ) is False

            # Add 2nd consecutive failure -> enters backoff!
            db.add(AgentJob(
                id="fail_2",
                user_id=1,
                agent="proactive_ai",
                task="judge",
                status="failed",
                started_at=now - timedelta(hours=1),
                result={"failure": "IncompleteResponse", "failure_code": "IncompleteResponse", "provider_fingerprint": fp},
            ))
            await db.commit()
            assert await is_silent_agent_in_backoff(
                db, 1, agent="proactive_ai", now=now, config_fingerprint=fp, config_updated_at=updated_at,
            ) is True

            # User updates their AI provider config -> backoff resets immediately!
            setting.model = "gpt-4o-mini"
            setting.updated_at = now - timedelta(minutes=5)
            await db.commit()

            new_fp, new_updated_at = await get_active_ai_config_state(db, 1)
            assert new_fp != fp
            assert await is_silent_agent_in_backoff(
                db, 1, agent="proactive_ai", now=now, config_fingerprint=new_fp, config_updated_at=new_updated_at,
            ) is False
    finally:
        await engine.dispose()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_p13_understanding_token_estimate_and_retry_shrink():
    # Build 40 rich Chinese experiences so Attempt 1, 2, 3 visibly shrink.
    fake_exps = [
        SimpleNamespace(
            id=f"exp_{i}",
            kind="conversation_summary",
            source_key=f"conv:{i}",
            evidence_group="chat",
            source_version="v1",
            recorded_at=datetime(2026, 12, 18, 10, 0, 0) - timedelta(hours=i),
            first_seen_at=datetime(2026, 12, 18, 10, 0, 0) - timedelta(hours=i),
            payload={
                "eligible": True,
                "summary": f"第{i}次学习复盘：" + "上下文窗口裁剪与前缀缓存边界推导存在混淆，需要结合反例验证。" * 8,
            },
        )
        for i in range(40)
    ]
    schema = CandidateBatch.model_json_schema()

    rows1, _, payload1 = _fit_understanding_discovery_payload(
        fake_exps, [], system_prompt=UNDERSTANDING_SYSTEM_PROMPT, schema=schema, attempt_count=1,
    )
    rows2, _, payload2 = _fit_understanding_discovery_payload(
        fake_exps, [], system_prompt=UNDERSTANDING_SYSTEM_PROMPT, schema=schema, attempt_count=2,
    )
    rows3, _, payload3 = _fit_understanding_discovery_payload(
        fake_exps, [], system_prompt=UNDERSTANDING_SYSTEM_PROMPT, schema=schema, attempt_count=3,
    )
    assert len(rows1) > len(rows2) > len(rows3) >= 1
    assert len(payload1) > len(payload2) > len(payload3)

    # Verify JobMeter.call uses estimate_tokens rather than inflated UTF-8 byte length.
    tmp, engine, factory = await _make_session_factory()
    try:
        from app.models.understanding import UnderstandingPreference
        now = utc_now_db()
        async with factory() as db:
            db.add(UnderstandingPreference(user_id=1, analysis_enabled=True, graph_enabled=False, revision=1))
            db.add(AgentJob(
                id="u_job_1",
                user_id=1,
                agent="understanding",
                task="analyze",
                status="running",
                lease_owner="lease-1",
                lease_expires_at=now + timedelta(minutes=5),
                payload={"preference_revision": 1},
                checkpoint={"calls": []},
                started_at=now,
            ))
            await db.commit()

        class DummyProvider:
            model = "mock-understanding"
            max_output_tokens = 2400

            def clear_last_usage(self):
                pass

            def get_last_usage(self):
                return {"total_tokens": 500}

            async def chat(self, messages, system_prompt=None, temperature=0.1):
                return '{"candidates": [], "abstention_reason": "ok"}'

        chinese_msg = [{"role": "user", "content": "学习复盘与错题分析记录。" * 600}]
        utf8_bytes = len(json.dumps([chinese_msg, "系统提示词"], ensure_ascii=False).encode())
        meter = JobMeter(factory, "u_job_1", 1, "lease-1")
        await meter.call(DummyProvider(), chinese_msg, "系统提示词")

        async with factory() as db:
            job = await db.get(AgentJob, "u_job_1")
            reserved = int(job.checkpoint["calls"][0]["reserved_tokens"])
            assert reserved < (utf8_bytes + 2400) * 0.6
    finally:
        await engine.dispose()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_p21_note_diagnosis_local_night_quota_global_budget_and_recovery():
    # 23:30 and 01:15 next morning in Asia/Shanghai share the EXACT same local night key.
    late_night_utc = datetime(2026, 12, 18, 15, 30, 0)   # 2026-12-18 23:30 +08
    early_morn_utc = datetime(2026, 12, 18, 17, 15, 0)   # 2026-12-19 01:15 +08
    assert local_night_window_key(late_night_utc, "Asia/Shanghai") == "2026-12-18"
    assert local_night_window_key(early_morn_utc, "Asia/Shanghai") == "2026-12-18"

    tmp, engine, factory = await _make_session_factory()
    try:
        async with factory() as db:
            # Fill study_brief_gen daily cap (2/2) first: note_diagnosis MUST NOT be starved!
            for idx in range(2):
                db.add(AgentJob(
                    id=f"brief_{idx}",
                    user_id=1,
                    agent="study_brief_gen",
                    task="prepare",
                    status="completed",
                    started_at=late_night_utc - timedelta(hours=3 + idx),
                    result={"usage": {"run_model_calls": 1, "run_estimated_total_tokens": 1200}},
                ))
            await db.commit()

            claimed_ids = []
            # 2 claims at 23:30 + 1 claim at 01:15 -> hits NIGHTLY_NOTE_DIAGNOSIS_CAP (3).
            for idx, moment in enumerate([late_night_utc, late_night_utc + timedelta(minutes=5), early_morn_utc]):
                jid = await _claim_diagnosis(db, 1, note_id=100 + idx, digest=f"hash_{idx}", estimate=1500, now=moment)
                assert jid is not None
                claimed_ids.append(jid)
            await db.commit()
            assert len(claimed_ids) == NIGHTLY_NOTE_DIAGNOSIS_CAP

            # 4th claim in the same overnight window (01:30) is blocked by per-night cap!
            blocked = await _claim_diagnosis(
                db, 1, note_id=999, digest="hash_4", estimate=1500,
                now=early_morn_utc + timedelta(minutes=15),
            )
            assert blocked is None

            # Global daily user budget MUST count both study_brief_gen (2) and note_diagnosis (3) = 5 calls!
            budget = await get_agent_kernel_daily_budget(
                db, 1, model_call_limit=20, estimated_token_limit=100000, now=early_morn_utc,
            )
            assert budget["model_calls"] == 5
            assert budget["estimated_tokens"] == 2 * 1200 + 3 * 1500

            # Expired running note_diagnosis jobs MUST be reaped by recover_expired_agent_kernel_jobs!
            recovered = await recover_expired_agent_kernel_jobs(db, now=early_morn_utc + timedelta(minutes=10))
            await db.commit()
            assert recovered == 3
            reaped = await db.get(AgentJob, claimed_ids[0])
            assert reaped.status == "failed"
            assert reaped.lease_expires_at is None
    finally:
        await engine.dispose()
        tmp.cleanup()


@pytest.mark.asyncio
async def test_p22_auto_tag_releases_db_checks_version_and_uses_runner(monkeypatch):
    tmp, engine, factory = await _make_session_factory()
    try:
        async with factory() as db:
            card1 = AnkiCard(
                user_id=1,
                front="什么是 KV Cache？",
                back="缓存注意力机制中已计算的 Key 和 Value 向量，避免重复计算。",
                tags_source="auto",
            )
            card2 = AnkiCard(
                user_id=1,
                front="什么是梯度消失？",
                back="深层网络反向传播中梯度逐层连乘趋近于零的现象。",
                tags_source="auto",
            )
            db.add_all([card1, card2])
            await db.commit()
            card1_id, card2_id = int(card1.id), int(card2.id)

        started = asyncio.Event()
        release = asyncio.Event()

        class SlowTagProvider:
            model = "mock-tagger"
            max_output_tokens = 2048

            def __init__(self, should_block: bool):
                self.should_block = should_block
                self.closed = False

            async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None):
                if self.should_block:
                    started.set()
                    await release.wait()
                return json.dumps({
                    "category": "深度学习",
                    "tags": ["核心机制", "性能优化"],
                    "matched_concept": "KV Cache" if self.should_block else "梯度消失",
                }, ensure_ascii=False)

            async def aclose(self):
                self.closed = True

        slow_provider = SlowTagProvider(should_block=True)
        monkeypatch.setattr(review_auto_tag_service, "async_session_maker", factory)
        monkeypatch.setattr(review_auto_tag_service.asyncio, "sleep", AsyncMock(return_value=None))

        with patch.object(
            review_auto_tag_service,
            "_create_classifier_provider",
            new=AsyncMock(return_value=slow_provider),
        ):
            task = asyncio.create_task(review_auto_tag_service._run_anki_auto_tag_task(card1_id, 1))
            await asyncio.wait_for(started.wait(), timeout=2.0)

            # While LLM runs, user edits card1 manually -> sync_version increments & tags_source='manual'.
            async with factory() as db2:
                await lock_user_mutation(db2, 1)
                c = await db2.get(AnkiCard, card1_id)
                c.category = "我的手写分类"
                c.tags = "手写标签"
                c.tags_source = "manual"
                await db2.commit()

            release.set()
            await asyncio.wait_for(task, timeout=3.0)

        assert slow_provider.closed is True
        async with factory() as db:
            c1 = await db.get(AnkiCard, card1_id)
            assert c1.category == "我的手写分类"
            assert c1.tags == "手写标签"
            assert c1.tags_source == "manual"

        # Verify happy path scheduled through bounded BackgroundTaskRunner + drain_background_runners!
        fast_provider = SlowTagProvider(should_block=False)
        monkeypatch.setattr(review_auto_tag_service, "_should_schedule_background", lambda: True)
        with patch.object(
            review_auto_tag_service,
            "_create_classifier_provider",
            new=AsyncMock(return_value=fast_provider),
        ):
            scheduled_task = review_auto_tag_service.schedule_anki_auto_tag(card2_id, 1)
            assert scheduled_task is not None
            assert scheduled_task.get_name().startswith("review-auto-tag:")
            await drain_background_runners(timeout=5.0)

        assert fast_provider.closed is True
        assert review_auto_tag_runner.pending_count == 0
        async with factory() as db:
            c2 = await db.get(AnkiCard, card2_id)
            assert c2.category == "深度学习"
            assert c2.tags_source == "auto"
            assert c2.ai_classified_at is not None
    finally:
        await engine.dispose()
        tmp.cleanup()
