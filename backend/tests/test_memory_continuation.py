from dataclasses import replace
from datetime import datetime, timedelta
import json

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.goal import Goal, Task
from app.models.memory import ConversationSummary, UserMemory
from app.models.understanding import BehavioralHypothesis, Experience, UnderstandingPreference
from app.models.progress import OutputEvaluation
from app.models.question import ReviewSchedule
from app.models.user import User
from app.services.context_builder import build_personal_context
from app.services.context_policy import ContextRequest
from app.services.memory_continuation_service import build_continuation_card

NOW = datetime(2026, 11, 2, 17)  # Shanghai: Nov 3 01:00


@pytest.mark.asyncio
async def test_first_turn_greeting_keeps_continuation_and_pinned_only(monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_CONTINUATION_ENABLED", True)
    monkeypatch.setattr(settings, "MEMORY_CONTEXT_SEGMENTS_ENABLED", True)
    monkeypatch.setattr(settings, "MEMORY_SEMANTIC_ENABLED", False)
    monkeypatch.setattr(settings, "MEMORY_DECISION_MODE", "off")
    monkeypatch.setattr(settings, "UNDERSTANDING_ENABLED", True)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        owner = User(username="greeting", email="greeting@eval.invalid", hashed_password="x")
        db.add(owner)
        await db.flush()
        current = ChatConversation(user_id=owner.id, title="new", updated_at=NOW)
        previous = ChatConversation(user_id=owner.id, title="recursion", updated_at=NOW-timedelta(days=1))
        db.add_all([current, previous])
        await db.flush()
        pinned = UserMemory(user_id=owner.id, memory_key="解释偏好", memory_value="先给一个简短例子",
            status="active", review_status="confirmed", is_locked=True)
        ordinary = UserMemory(user_id=owner.id, memory_key="复习偏好", memory_value="用紫杉卡片复习",
            status="active", review_status="confirmed", created_at=NOW, updated_at=NOW)
        summary = ConversationSummary(user_id=owner.id, conversation_id=previous.id,
            summary="上次讲到递归终止条件，下次独立写阶乘。")
        db.add_all([pinned, ordinary, summary,
            CoachPreference(user_id=owner.id, cross_conversation_enabled=True),
            UnderstandingPreference(user_id=owner.id, analysis_enabled=True, consume_enabled=True),
            Experience(id="greeting-experience", user_id=owner.id, source_key="chat:old",
                source_version="1", evidence_group="chat:old", kind="chat", occurred_at=NOW,
                payload={"text": "练习矩阵乘法的经历"}),
            BehavioralHypothesis(id="greeting-hypothesis", user_id=owner.id, fingerprint="greeting",
                statement="画图可能帮助理解矩阵乘法", discovery_cutoff=NOW)])
        await db.commit()
        request = replace(ContextRequest.from_query("你好", now=NOW), conversation_id=current.id)
        bundle = await build_personal_context(db, owner.id, "你好", request=request)
        assert bundle.diagnostics["sources"]["zero_hit"] is True
        cards = [item for item in bundle.items if item.kind == "continuation"]
        assert len(cards) == 1
        assert len(cards[0].content["text"]) <= 600
        assert "递归终止条件" in cards[0].content["text"]
        assert f"summary:{summary.id}" in {ref["source"] for ref in cards[0].content["source_refs"]}
        assert {item.source for item in bundle.items} == {f"memory:{pinned.id}", cards[0].source}
        assert not any(item.source.startswith(("experience:", "hypothesis:", "understanding:"))
                       for item in bundle.items)
        db.add(ChatMessage(conversation_id=current.id, role="user", content="你好", status="completed"))
        await db.flush()
        later = await build_personal_context(db, owner.id, "你好", request=request)
        assert later.diagnostics["sources"]["zero_hit"] is True
        assert {item.source for item in later.items} == {f"memory:{pinned.id}"}
    await engine.dispose()


@pytest.mark.asyncio
async def test_first_turn_card_is_bounded_grounded_timezone_aware_and_private(monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_CONTINUATION_ENABLED", True)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        owner = User(username="card-owner", email="card@eval.invalid", hashed_password="x")
        other = User(username="card-other", email="other-card@eval.invalid", hashed_password="x")
        db.add_all([owner, other]); await db.flush()
        pref = CoachPreference(user_id=owner.id, cross_conversation_enabled=True, time_zone="Asia/Shanghai")
        old = ChatConversation(user_id=owner.id, title="递归", updated_at=NOW-timedelta(days=1))
        current = ChatConversation(user_id=owner.id, title="new", updated_at=NOW)
        foreign = ChatConversation(user_id=other.id, title="foreign", updated_at=NOW)
        goal = Goal(user_id=owner.id, title="编程", status="active")
        db.add_all([pref, old, current, foreign, goal]); await db.flush()
        summary = ConversationSummary(user_id=owner.id, conversation_id=old.id,
            summary="上次学递归终止条件；下一步独立写阶乘并跟踪 factorial(3)。"+"可追溯记录。" * 300)
        foreign_summary = ConversationSummary(user_id=other.id, conversation_id=foreign.id,
            summary="其他账户秘密暗号")
        task = Task(goal_id=goal.id, title="独立练习递归", status="in_progress")
        db.add_all([summary, foreign_summary, task]); await db.flush()
        db.add(OutputEvaluation(user_id=owner.id, task_id=task.id, score=60,
            next_actions=json.dumps(["手动跟踪 factorial(3)"]),
            assessment_meta={"comparison": {"comparable": True, "changes": [{"name": "终止条件"}]},
                             "next_step": {"kind": "revise"}}))
        for index, stamp in enumerate([datetime(2026,11,2,18), datetime(2026,11,3,15,59),
                                       datetime(2026,11,3,16), datetime(2026,11,1,10)]):
            db.add(ReviewSchedule(user_id=owner.id, item_type="chapter", item_id=index+1,
                scheduled_date=stamp, status="pending", is_archived=False))
        db.add(ReviewSchedule(user_id=owner.id, item_type="chapter", item_id=99,
            scheduled_date=NOW, status="pending", is_archived=True))
        db.add(ReviewSchedule(user_id=other.id, item_type="chapter", item_id=1,
            scheduled_date=NOW, status="pending", is_archived=False))
        await db.commit()
        request = replace(ContextRequest.from_query("我们上次说到哪了？", now=NOW,
                          time_zone="Asia/Shanghai"), conversation_id=current.id)
        card = await build_continuation_card(db, owner.id, request)
        assert len(card.content["text"]) <= 600
        assert "递归终止条件" in card.content["text"]
        assert "手动跟踪 factorial(3)" in card.content["text"]
        assert "今天待复习（含积压）：3 项" in card.content["text"]
        assert "其他账户秘密暗号" not in card.content["text"]
        assert all(ref.get("version") for ref in card.content["source_refs"])
        assert f"summary:{summary.id}" in {r["source"] for r in card.content["source_refs"]}
        assert await build_continuation_card(db, other.id, request) is None
        pref.cross_conversation_enabled = False
        await db.flush()
        without_history = await build_continuation_card(db, owner.id, request)
        assert not any(r["source"].startswith("summary:") for r in without_history.content["source_refs"])
        db.add(ChatMessage(conversation_id=current.id, role="user", content="第一轮", status="completed"))
        await db.flush()
        assert await build_continuation_card(db, owner.id, request) is None
    await engine.dispose()
