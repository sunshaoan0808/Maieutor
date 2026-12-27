"""Step 0 regression tests: dynamic-window distillation, A06 memory/DNA integrity, A07 note diagnosis."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.model_profile import ModelProfile
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.memory import UserMemory
from app.models.note import Note
from app.models.note_diagnosis import NoteDiagnosisRecord
from app.models.user import User
from app.services.conversation_digest_service import MemoryCandidate, _apply_memory_candidate
from app.services.learner_dna_distillation_service import (
    _collect_learner_snapshot,
    _count_substantive_user_turns,
    sanitize_learner_dna,
)
from app.services.material_distillation_service import (
    run_chapter_distillation,
    run_document_distillation,
)
from app.services.memory_decision_policy import record_or_promote_tentative_memory
from app.services.note_diagnosis_service import (
    compute_note_hash,
    diagnose_note,
    get_recoverable_note_probe,
    list_active_note_probes,
    run_nightly_note_diagnosis_cycle,
    update_note_probe_status,
)
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'step0.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory.begin() as db:
        db.add(User(id=1, username="step0_user", email="step0@test.local", hashed_password="x", is_active=True))
    try:
        yield factory
    finally:
        await engine.dispose()


class _RecordingDistillProvider:
    def __init__(self, *, context_window: int, max_output: int = 8192):
        self.model = "qwen3-test"
        self.provider_name = "openai"
        self.base_url = "https://api.example.com/v1"
        self.max_output_tokens = max_output
        self.model_profile = ModelProfile(
            model=self.model,
            base_url_hash="test",
            context_window=context_window,
            max_output=max_output,
            sources={"context_window": "user", "max_output": "user"},
        )
        self.seen_prompts: list[str] = []

    async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None, reasoning_effort=None):
        del system_prompt, temperature, max_tokens, reasoning_effort
        prompt = messages[0]["content"]
        self.seen_prompts.append(prompt)
        concepts = []
        if "中段关键定理：若未观测首球颜色则第二次边际概率仍为红球初始比例。" in prompt:
            concepts.append({
                "title": "未观测首球时的边际概率",
                "quote": "中段关键定理：若未观测首球颜色则第二次边际概率仍为红球初始比例。",
                "requires": ["等概率抽取", "未观测首球结果"],
                "supports": "第二次抽到红球的边际概率保持初始比例不变",
                "does_not_establish": ["不能推出已经放回"],
                "probe": "第一次不看颜色时，第二次抽红概率为何不变？",
                "rubric": "区分物理剩余球数与观察者可用信息",
            })
        if "尾部终极条件：当且仅当第一次颜色已公布时才更新后验样本空间。" in prompt:
            concepts.append({
                "title": "已公布结果触发条件更新",
                "quote": "尾部终极条件：当且仅当第一次颜色已公布时才更新后验样本空间。",
                "requires": ["不放回抽样", "已知第一次结果"],
                "supports": "需根据已观测颜色更新剩余样本空间",
                "does_not_establish": ["不能把已知结果外推到未知结果"],
                "probe": "已知首次为红与未看颜色的区别是什么？",
                "rubric": "准确指出信息条件变化",
            })
        return json.dumps({"summary_index": "覆盖全文关键条件与边界", "concepts": concepts}, ensure_ascii=False)

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_step0a_chapter_and_document_distillation_respect_model_window_without_12k_truncation(sessions):
    head_pad = ("这是背景推导段落，用于拉长正文篇幅以超过历史一万二千字截断上限。\n\n") * 260
    middle_key = "中段关键定理：若未观测首球颜色则第二次边际概率仍为红球初始比例。\n\n"
    tail_pad = ("这是进阶应用示例段落，继续延伸本节内容以便检验末尾条件不被丢弃。\n\n") * 260
    tail_key = "尾部终极条件：当且仅当第一次颜色已公布时才更新后验样本空间。"
    long_text = head_pad + middle_key + tail_pad + tail_key
    assert len(long_text) > 16_000

    async with sessions.begin() as db:
        mat = Material(user_id=1, title="概率论长文.md", file_type="md", content=long_text, doc_role="textbook")
        db.add(mat)
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第3章 条件概率", order_index=1, content=long_text)
        db.add(ch)
        await db.flush()
        mat_id, ch_id = int(mat.id), int(ch.id)

    # 1) Large-window model receives the ENTIRE 16k+ chapter in 1 single call without truncation.
    big_ch_provider = _RecordingDistillProvider(context_window=128_000, max_output=16_384)
    res_ch = await run_chapter_distillation(
        sessions, 1, mat_id, ch_id, provider_override=big_ch_provider, force=True,
    )
    assert res_ch["status"] == "completed"
    assert res_ch["verified_status"] == "auto_verified"
    assert len(big_ch_provider.seen_prompts) == 1
    assert "中段关键定理" in big_ch_provider.seen_prompts[0]
    assert "尾部终极条件" in big_ch_provider.seen_prompts[0]
    assert res_ch["concepts"] == 2

    # 2) Large-window single-document distillation preserves middle AND tail (no "[...中段略...]").
    big_doc_provider = _RecordingDistillProvider(context_window=128_000, max_output=16_384)
    res_doc = await run_document_distillation(
        sessions, 1, mat_id, provider_override=big_doc_provider, force=True,
    )
    assert res_doc["status"] == "completed"
    assert len(big_doc_provider.seen_prompts) == 1
    assert "[...中段略...]" not in big_doc_provider.seen_prompts[0]
    assert "中段关键定理" in big_doc_provider.seen_prompts[0]
    assert "尾部终极条件" in big_doc_provider.seen_prompts[0]
    assert res_doc["concepts"] == 2

    # 3) Small-window model losslessly segments head/middle/tail and merges verified cards across segments.
    small_provider = _RecordingDistillProvider(context_window=4_096, max_output=1_024)
    res_small = await run_chapter_distillation(
        sessions, 1, mat_id, ch_id, provider_override=small_provider, force=True,
    )
    assert res_small["status"] == "completed"
    assert len(small_provider.seen_prompts) >= 2
    assert res_small["concepts"] == 2
    async with sessions() as db:
        row = await db.scalar(
            select(MaterialDistillation).where(
                MaterialDistillation.user_id == 1,
                MaterialDistillation.chapter_id == ch_id,
            )
        )
        assert row is not None and row.payload_json.get("segment_count", 0) >= 2


@pytest.mark.asyncio
async def test_a06_root_dedup_concurrent_writers_and_ungrounded_chain_guard(sessions):
    now = utc_now_db()

    # Same root error flowing through digest, sleep, wrong_question, and anki counts ONCE.
    async with sessions.begin() as db:
        r1, out1 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="cond_prob_slip",
            memory_value="不放回条件概率计算时易漏减分母", category="weakness",
            source_type="conversation_digest",
            evidence_entry={"kind": "chat_turn", "root_id": "attempt:err-42"},
            now=now,
        )
        r2, out2 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="cond_prob_slip",
            memory_value="不放回条件概率计算时易漏减分母", category="weakness",
            source_type="sleep_consolidation",
            evidence_entry={"kind": "sleep_summary", "root_id": "attempt:err-42"},
            now=now + timedelta(hours=12),
        )
        r3, out3 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="cond_prob_slip",
            memory_value="不放回条件概率计算时易漏减分母", category="weakness",
            source_type="wrong_question",
            evidence_entry={"kind": "wrong_question", "root_id": "attempt:err-42"},
            now=now + timedelta(days=1),
        )
        assert (out1, out2, out3) == ("observed_yellow", "observed_yellow", "observed_yellow")
        assert r1.id == r2.id == r3.id
        assert r3.status == "tentative"

        # Derived chain explicitly lacking root_id must NEVER promote.
        _, out_ungrounded = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="cond_prob_slip",
            memory_value="不放回条件概率计算时易漏减分母", category="weakness",
            source_type="summary",
            evidence_entry={"kind": "summary", "root_id": ""},
            now=now + timedelta(days=2),
        )
        assert out_ungrounded == "observed_yellow"
        assert r3.status == "tentative"

    # Two concurrent writers with the SAME root_id still count as 1 and never promote.
    async def _write_same_root():
        async with sessions.begin() as db:
            return await record_or_promote_tentative_memory(
                db, user_id=1, memory_key="concurrent_slip",
                memory_value="画递归树时偶尔漏掉终止条件", category="weakness",
                source_type="conversation_digest",
                evidence_entry={"kind": "chat_turn", "root_id": "attempt:concurrent-1"},
                now=now,
            )

    (c1, o1), (c2, o2) = await asyncio.gather(_write_same_root(), _write_same_root())
    assert o1 == "observed_yellow" and o2 == "observed_yellow"
    assert c1.id == c2.id

    # A genuinely distinct second root DOES promote to green active!
    async with sessions.begin() as db:
        r4, out4 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="cond_prob_slip",
            memory_value="不放回条件概率计算时易漏减分母", category="weakness",
            source_type="wrong_question",
            evidence_entry={"kind": "wrong_question", "root_id": "attempt:err-99"},
            now=now + timedelta(days=3),
        )
        assert out4 == "promoted_green"
        assert r4.status == "active" and r4.review_status == "confirmed"

    # User-rejected memory key must never be auto-promoted by background tentative sightings.
    async with sessions.begin() as db:
        db.add(UserMemory(
            user_id=1, memory_key="rejected_habit", memory_value="偏好纯英文讲解",
            category="style", status="ignored", review_status="rejected",
        ))
        await db.flush()
        _, rej_o1 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="rejected_habit", memory_value="偏好纯英文讲解",
            category="style", evidence_entry={"root_id": "chat_msg:501"}, now=now,
        )
        row_rej, rej_o2 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="rejected_habit", memory_value="偏好纯英文讲解",
            category="style", evidence_entry={"root_id": "chat_msg:502"}, now=now + timedelta(days=1),
        )
        assert rej_o1 == "observed_yellow" and rej_o2 == "observed_yellow"
        assert row_rej.status == "tentative"


@pytest.mark.asyncio
async def test_a06_dna_turn_count_dedups_variant_groups_and_sanitizes_labels(sessions):
    now = utc_now_db()
    async with sessions.begin() as db:
        conv = ChatConversation(user_id=1, title="变体去重测试")
        db.add(conv)
        await db.flush()
        # 8 variants in ONE variant group (7 inactive + 1 active) must count as ONLY 1 turn!
        for idx in range(1, 9):
            db.add(ChatMessage(
                conversation_id=conv.id,
                role="user",
                status="completed",
                content=f"这是第 {idx} 次重新发送同一条概率条件问题",
                variant_group_id="vg-same-turn",
                variant_index=idx,
                is_active_variant=(idx == 8),
                created_at=now - timedelta(minutes=10 - idx),
            ))
        await db.flush()
        assert await _count_substantive_user_turns(db, 1) == 1

        # Add 7 more distinct active turns -> total reaches 8 and unlocks eligibility.
        for idx in range(2, 9):
            db.add(ChatMessage(
                conversation_id=conv.id,
                role="user",
                status="completed",
                content=f"独立的有效学习提问第 {idx} 轮，请分析关键条件",
                variant_group_id=f"vg-distinct-{idx}",
                variant_index=1,
                is_active_variant=True,
                created_at=now - timedelta(minutes=idx),
            ))
        await db.flush()
        assert await _count_substantive_user_turns(db, 1) == 8

        snapshot = await _collect_learner_snapshot(db, 1, now=now, force=False)
        assert snapshot["eligible"] is True
        # Inactive historical variants must never leak into snapshot prompt input.
        assert "第 1 次重新发送" not in snapshot["prompt_input"]
        assert "第 8 次重新发送" in snapshot["prompt_input"]

    # Personality labels dropped/rewritten, and hallucinated evidence_count clamped to real source count.
    cleaned = sanitize_learner_dna(
        {
            "absorption_style": "先看直观例子再推导公式",
            "recurring_blind_spots": [
                {"pattern": "性格马虎粗心大意", "evidence_count": 9, "scope": "全局"},
                {"pattern": "计算条件概率时容易漏看是否放回条件", "evidence_count": 9, "scope": "概率论"},
            ],
            "mental_model_shifts": [
                {"current_habit": "粗心马虎", "gentle_shift": "多读题", "scope": "全局"},
                {"current_habit": "看到不放回就直接改分母条件", "gentle_shift": "先核对第一次结果是否已公布", "scope": "概率论"},
            ],
        },
        version=1,
        max_evidence_count=1,
    )
    assert len(cleaned["recurring_blind_spots"]) == 1
    assert cleaned["recurring_blind_spots"][0]["evidence_count"] == 1
    assert "马虎" not in cleaned["recurring_blind_spots"][0]["pattern"]
    assert len(cleaned["mental_model_shifts"]) == 1


@pytest.mark.asyncio
async def test_a07_note_diagnosis_fake_quote_same_second_edit_revocation_and_recovery(sessions):
    now = utc_now_db()
    fact = "只有当第一次颜色已知时，第二次抽红概率才需按剩余球更新；若未观测颜色则保持初始比例。"
    note_body = (
        "复习概率论第三章条件概率与样本空间笔记：只要是不放回抽样，第二次抽红概率就一定和第一次不同，"
        "必然发生改变，无论第一次有没有看到球的颜色都要直接减少剩余红球与总球数。"
    )

    async with sessions.begin() as db:
        db.add(CoachPreference(
            user_id=1, enabled=True, sleep_consolidation_enabled=True,
            ai_judgement_enabled=True, time_zone="UTC",
        ))
        mat = Material(
            user_id=1, title="概率论教材.md", file_type="md", doc_role="textbook",
            content=f"第三章 条件概率与独立性\n\n{fact}\n\n以上结论可通过对称性与全概率公式验证。",
            updated_at=now - timedelta(minutes=5),
        )
        db.add(mat)
        await db.flush()
        note_fake = Note(
            user_id=1, title="条件概率笔记（伪引文用例）", content=note_body + "（伪引文测试）", material_id=mat.id,
            created_at=now - timedelta(minutes=3), updated_at=now - timedelta(minutes=3),
        )
        note = Note(
            user_id=1, title="条件概率笔记", content=note_body, material_id=mat.id,
            created_at=now - timedelta(minutes=2), updated_at=now - timedelta(minutes=2),
        )
        db.add_all([note_fake, note])
        await db.flush()
        mat_id, fake_note_id, note_id = int(mat.id), int(note_fake.id), int(note.id)

    # 1) Fabricated note_excerpt MUST be rejected at build time (never surfaced).
    class _StubProvider:
        def __init__(self, payload: dict):
            self.payload = payload

        async def chat(self, messages, system_prompt=None, temperature=0.15):
            del messages, system_prompt, temperature
            return json.dumps(self.payload, ensure_ascii=False)

        async def aclose(self):
            return None

    fake_provider = _StubProvider({
        "has_issue": True,
        "issue_type": "missing_boundary",
        "note_excerpt": "这是一句笔记里根本不存在的伪造原句",
        "material_evidence": fact,
        "socratic_probe": "如果第一次抽完不看颜色，第二次抽到红球的概率还会改变吗？",
    })
    async with sessions() as db:
        fake_note_obj = await db.get(Note, fake_note_id)
        with patch("app.services.note_diagnosis_service._create_diagnosis_provider", new=AsyncMock(return_value=fake_provider)):
            rec = await diagnose_note(db, 1, fake_note_obj, force=True, allow_llm=True)
        assert rec is not None and rec.status == "no_issue" and rec.socratic_probe is None

    # 2) Valid double-grounded probe is created, surfaced without duplicate push, and recoverable until dismissed.
    good_provider = _StubProvider({
        "has_issue": True,
        "issue_type": "missing_boundary",
        "note_excerpt": "只要是不放回抽样，第二次抽红概率就一定和第一次不同",
        "material_evidence": fact,
        "socratic_probe": "如果第一次抽完不看颜色，第二次抽到红球的概率还会改变吗？",
    })
    async with sessions() as db:
        note_obj = await db.get(Note, note_id)
        with patch("app.services.note_diagnosis_service._create_diagnosis_provider", new=AsyncMock(return_value=good_provider)):
            rec = await diagnose_note(db, 1, note_obj, force=True, allow_llm=True)
        assert rec is not None and rec.status == "probe_ready"
        probe_id = int(rec.id)
        probe_created = rec.created_at

        # Proactive list returns probe_ready.
        proactive = await list_active_note_probes(db, 1, now=probe_created + timedelta(seconds=10))
        assert [p.id for p in proactive] == [probe_id]

        # User opens probe -> surfaced. Proactive push stops (no duplicate notify), recovery still finds it!
        await update_note_probe_status(db, 1, probe_id, "surfaced")
        await db.commit()
        assert await list_active_note_probes(db, 1, now=probe_created + timedelta(seconds=20)) == []
        recoverable = await list_active_note_probes(
            db, 1, now=probe_created + timedelta(seconds=20), include_surfaced=True,
        )
        assert [p.id for p in recoverable] == [probe_id]
        single = await get_recoverable_note_probe(db, 1, probe_id, now=probe_created + timedelta(seconds=20))
        assert single is not None and single.id == probe_id

        # 3) Same-second material content replacement invalidates probe immediately even when updated_at == created_at!
        mat_row = await db.get(Material, mat_id)
        orig_content = mat_row.content
        mat_row.content = "完全改写后的新版教材正文，已经不再包含旧的抽球结论与任何原句依据。" * 3
        mat_row.updated_at = probe_created  # exact same second!
        await db.commit()
        assert await get_recoverable_note_probe(db, 1, probe_id, now=probe_created + timedelta(seconds=30)) is None

        # Restore material text -> verify revoking consent also hides it immediately.
        mat_row.content = orig_content
        mat_row.updated_at = probe_created - timedelta(seconds=10)
        pref = await db.get(CoachPreference, 1)
        pref.sleep_consolidation_enabled = False
        await db.commit()
        assert await get_recoverable_note_probe(db, 1, probe_id, now=probe_created + timedelta(seconds=40)) is None

        # Restore consent -> dismiss permanently hides from BOTH proactive and recovery.
        pref.sleep_consolidation_enabled = True
        await db.commit()
        await update_note_probe_status(db, 1, probe_id, "dismissed")
        await db.commit()
        assert await list_active_note_probes(db, 1, now=probe_created + timedelta(seconds=50), include_surfaced=True) == []
        assert await get_recoverable_note_probe(db, 1, probe_id, now=probe_created + timedelta(seconds=50)) is None


@pytest.mark.asyncio
async def test_a07_nightly_rotation_covers_all_120_eligible_users_across_3_cycles_without_starvation(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'rotation120.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime(2026, 12, 27, 23, 0, 0)
    note_text = (
        "这是一条足够长的夜间复习笔记，详细记录了条件概率与样本空间更新的关键步骤、边界条件假设和疑惑点，"
        "确保超过夜间笔记诊断的最小字数门槛以便参与资格轮转。"
    )

    try:
        async with factory.begin() as db:
            # 120 eligible users (IDs 1..120) + 10 already-processed users (IDs 201..210)
            for uid in range(1, 121):
                db.add(User(id=uid, username=f"u{uid}", email=f"u{uid}@test.local", hashed_password="x", is_active=True))
                db.add(CoachPreference(
                    user_id=uid, enabled=True, sleep_consolidation_enabled=True,
                    ai_judgement_enabled=True, time_zone="UTC",
                ))
                db.add(Note(
                    user_id=uid, title=f"笔记{uid}", content=note_text,
                    created_at=now - timedelta(hours=2), updated_at=now - timedelta(hours=2),
                ))
            for uid in range(201, 211):
                db.add(User(id=uid, username=f"done{uid}", email=f"done{uid}@test.local", hashed_password="x", is_active=True))
                db.add(CoachPreference(
                    user_id=uid, enabled=True, sleep_consolidation_enabled=True,
                    ai_judgement_enabled=True, time_zone="UTC",
                ))
                n = Note(
                    user_id=uid, title=f"已处理{uid}", content=note_text,
                    created_at=now - timedelta(hours=2), updated_at=now - timedelta(hours=2),
                )
                db.add(n)
                await db.flush()
                db.add(NoteDiagnosisRecord(
                    user_id=uid, note_id=n.id, note_title=n.title,
                    note_content_hash=compute_note_hash(n.title, n.content),
                    status="no_issue", created_at=now - timedelta(hours=1),
                ))

        seen_all: set[int] = set()
        with patch(
            "app.services.note_diagnosis_service.diagnose_recent_notes_for_user",
            new=AsyncMock(return_value={"scanned": 0, "probes_created": 0, "probes": []}),
        ):
            for _ in range(3):
                res = await run_nightly_note_diagnosis_cycle(factory, now_utc=now, batch_limit=50)
                assert res["users_considered"] <= 50
                seen_all.update(res["considered_user_ids"])
                # Already-processed users (201..210) must never occupy candidate slots!
                assert all(uid <= 120 for uid in res["considered_user_ids"])

        assert seen_all == set(range(1, 121))
    finally:
        await engine.dispose()
