"""Tests for Three-Tier Silent Memory Autonomy (green/yellow/red), zero rigid daily cap, and auto-compaction."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import json

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.goal import Goal, Task
from app.models.memory import MemoryCompactionProposal, UserMemory
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.services.coach_sleep_memory import apply_sleep_candidates, validate_sleep_result
from app.services.memory_compaction_service import _similarity, scan_memory_compaction, undo_compaction
from app.services.memory_context_service import get_top_conversational_conflict_hint
from app.services.memory_decision_policy import (
    TENTATIVE_TTL_DAYS,
    classify_memory_autonomy_tier,
    expire_stale_tentative_memories,
    record_or_promote_tentative_memory,
)
from app.services.memory_service import list_memories
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def db_env():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="learner", email="learner@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


def test_autonomy_tier_classification():
    assert classify_memory_autonomy_tier(has_conflict=True, touches_locked=False) == "red"
    assert classify_memory_autonomy_tier(has_conflict=False, touches_locked=True) == "red"
    assert classify_memory_autonomy_tier(has_conflict=False, touches_locked=False, sensitive=True) == "red"
    assert classify_memory_autonomy_tier(has_conflict=False, touches_locked=False, explicit_user_statement=True) == "green"
    assert classify_memory_autonomy_tier(has_conflict=False, touches_locked=False, repeated_sighting=True) == "green"
    assert classify_memory_autonomy_tier(has_conflict=False, touches_locked=False) == "yellow"


@pytest.mark.asyncio
async def test_yellow_observation_pool_promotes_on_second_sighting_and_expires_when_stale(db_env):
    now = utc_now_db()
    async with db_env() as db:
        # 1st weak observation -> yellow tentative (NOT in staged, NOT in default user list_memories)
        row1, outcome1 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="pref_visual_first",
            memory_value="倾向先看架构图再看细节", category="style",
            confidence=0.62, source_type="conversation_digest", now=now,
        )
        assert outcome1 == "observed_yellow"
        assert row1.status == "tentative" and row1.review_status == "tentative"

        visible_default = await list_memories(db, 1)
        assert all(m["id"] != row1.id for m in visible_default)
        visible_all = await list_memories(db, 1, include_tentative=True)
        assert any(m["id"] == row1.id for m in visible_all)

        # 2nd consistent observation -> silently promotes to green active confirmed!
        row2, outcome2 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="pref_visual_first",
            memory_value="倾向先看架构图再看代码细节", category="style",
            confidence=0.68, source_type="sleep_consolidation", now=now + timedelta(days=2),
        )
        assert outcome2 == "promoted_green"
        assert row2.id == row1.id
        assert row2.status == "active" and row2.review_status == "confirmed" and row2.confirmed_by == "auto"

        # Another tentative item that never recurs -> silently expires after 14 days
        stale, outcome3 = await record_or_promote_tentative_memory(
            db, user_id=1, memory_key="ephemeral_mood",
            memory_value="今天暂时不想看公式", category="style",
            confidence=0.58, now=now,
        )
        assert outcome3 == "observed_yellow"
        expired_count = await expire_stale_tentative_memories(
            db, user_id=1, now=now + timedelta(days=TENTATIVE_TTL_DAYS + 1),
        )
        assert expired_count == 1
        refreshed = await db.get(UserMemory, stale.id)
        assert refreshed.status == "expired" and refreshed.review_status == "ignored"
        await db.commit()


@pytest.mark.asyncio
async def test_genuine_red_conflicts_never_dropped_by_daily_cap_and_surface_chat_hint(db_env):
    now = utc_now_db()
    async with db_env() as db:
        # Seed 6 confirmed memories on distinct topic keys
        topics = ["微积分推导", "线代矩阵", "概率分布", "操作分页", "网络拥塞", "编译词法"]
        for idx, topic in enumerate(topics):
            db.add(UserMemory(
                user_id=1, memory_key=f"habit_{idx}",
                memory_value=f"学习{topic}时喜欢先看完整公式", category="style",
                confidence=0.85, status="active", review_status="confirmed",
                confirmed_by="user", is_locked=0, last_seen_at=now - timedelta(days=1),
            ))
        await db.commit()

    # Build 6 genuine conflicting sleep candidates (exceeds old daily cap of 3!)
    evidence = [
        {"source": f"chat:{idx}", "version": "1", "quote": f"我学{topic}讨厌先看公式，改成直接给生活例子"}
        for idx, topic in enumerate(topics)
    ]
    raw = {
        "candidates": [
            {
                "category": "preference",
                "key": f"habit_{idx}",
                "value": f"学习{topic}时不喜欢先看公式，直接给生活例子",
                "reason": "用户明确反悔",
                "evidence_refs": [{"source": f"chat:{idx}", "version": "1", "quote": evidence[idx]["quote"]}],
            }
            for idx, topic in enumerate(topics)
        ],
        "journal": "",
    }
    verified = validate_sleep_result(raw, evidence)
    async with db_env() as db:
        res = await apply_sleep_candidates(
            db, user_id=1, local_date=date(2026, 12, 27), verified=verified, evidence=evidence, now=now,
        )
        # All 6 genuine red conflicts must surface to staged (ZERO dropped by rigid daily cap!)
        assert len(res["staged_memory_ids"]) == 6
        await db.commit()

        # Conversational conflict hint returns at most 1 topic-relevant conflict
        hint = await get_top_conversational_conflict_hint(db, 1, "微积分推导", now=now)
        assert hint is not None
        assert hint["memory_key"] == "habit_0"
        assert "manage_memories" in hint["hint"]


@pytest.mark.asyncio
async def test_compaction_auto_merges_085_similarity_and_auto_evolves_48h_retest_with_undo(db_env):
    now = utc_now_db()
    async with db_env() as db:
        # 1. Two highly similar non-conflicting memories (~0.875 similarity, strictly in [0.82, 0.90))
        m1 = UserMemory(
            user_id=1, memory_key="k_example_1",
            memory_value="学新概念时习惯先看一个直观的生活例子再看数学定义",
            category="preference", confidence=0.82, status="active",
            review_status="confirmed", confirmed_by="auto", last_seen_at=now,
        )
        m2 = UserMemory(
            user_id=1, memory_key="k_example_2",
            memory_value="学新概念时习惯先看一个直观的生活案例再看核心定义",
            category="preference", confidence=0.80, status="active",
            review_status="confirmed", confirmed_by="auto", last_seen_at=now,
        )
        assert 0.82 <= _similarity(m1.memory_value, m2.memory_value) < 0.90
        # 2. A weakness with a verified >=48h independent retest pass
        goal = Goal(user_id=1, title="系统原理")
        db.add(goal)
        await db.flush()
        task = Task(goal_id=goal.id, title="独立复测", status="pending")
        db.add(task)
        await db.flush()
        ev = OutputEvaluation(
            user_id=1, task_id=task.id, score=0, passed=False,
            output_text="原始回答", grounding="answer_key",
            assessment_meta={"hint_exposure": "none"},
            created_at=now - timedelta(hours=60),
        )
        db.add_all([m1, m2, ev])
        await db.flush()
        rt = OutcomeRetest(
            user_id=1, goal_id=goal.id, task_id=task.id,
            evaluation_id=ev.id, due_date=now.date(), mode="variant",
            status="passed", answer_without_hints=True,
            response_score=100, evidence_quality="answer_key",
            evidence_kind="objective_exam", response_text="独立回答",
            completed_at=now - timedelta(hours=1),
            created_at=now - timedelta(days=2),
            source_ref={},
        )
        db.add(rt)
        await db.flush()
        m_weak = UserMemory(
            user_id=1, memory_key="weak_cache",
            memory_value="对多级缓存一致性状态机切换经常混淆",
            category="weakness", confidence=0.85, status="active",
            review_status="confirmed", confirmed_by="auto",
            evidence=json.dumps([{"retest_id": rt.id}]), last_seen_at=now - timedelta(days=3),
        )
        db.add(m_weak)
        await db.commit()
        weak_id = m_weak.id

    async with db_env() as db:
        result = await scan_memory_compaction(db, 1, apply_safe_auto=True, use_llm=False, now=now)
        await db.commit()
        # Both similarity merge AND 48h retest evolution should auto-apply silently!
        assert result["auto_merged_groups"] >= 2
        evolved = await db.get(UserMemory, weak_id)
        assert evolved.category == "progress"

        # Lossless undo must cleanly revert the auto-evolved memory back to weakness
        evolve_prop = await db.scalar(
            select(MemoryCompactionProposal).where(
                MemoryCompactionProposal.user_id == 1,
                MemoryCompactionProposal.compaction_type == "evolve",
            )
        )
        assert evolve_prop is not None and evolve_prop.auto_applied is True
        await undo_compaction(db, 1, evolve_prop.merge_group_id)
        await db.commit()
        reverted = await db.get(UserMemory, weak_id)
        assert reverted.category == "weakness"
