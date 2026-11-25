from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.memory import UserMemory
from app.models.user import User
from app.services.context_policy import ContextRequest
from app.services.memory_context_service import select_memory_context
from app.services.memory_recall_service import half_life_days, freshness_weight, reinforce_previous_recall
from app.services.memory_source_service import memory_document

NOW = datetime(2026, 11, 10, 8)


@pytest.mark.parametrize("kind,category,memory_type,days", [
    ("stated", "profile", "semantic", 365),
    ("inferred", "preference", "semantic", 180),
    ("plan", "preference", "semantic", 30),
    ("stated", "event", "episodic", 14),
])
def test_type_mapping_and_recalled_freshness(kind, category, memory_type, days):
    row = SimpleNamespace(memory_kind=kind, category=category, memory_type=memory_type,
        is_locked=False, created_at=NOW-timedelta(days=days), last_seen_at=None, last_recalled_at=None)
    assert half_life_days(row) == days
    assert freshness_weight(row, NOW) == pytest.approx(.5)
    row.last_recalled_at = NOW
    assert freshness_weight(row, NOW) == 1
    row.last_recalled_at = None
    row.is_locked = True
    assert freshness_weight(row, NOW) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("followup,mutate,selected,expected", [
    ("继续", False, True, 1),
    ("好的，那就这样", False, True, 1),
    ("没有问题，继续", False, True, 1),
    ("但是我今天只有半小时", False, True, 1),
    ("不过我想先做题", False, True, 1),
    ("OK but faster", False, True, 1),
    ("不对，我说的是蓝色卡片", False, True, 0),
    ("不是这样", False, True, 0),
    ("你记错了", False, True, 0),
    ("你记反了", False, True, 0),
    ("记混了", False, True, 0),
    ("搞错了", False, True, 0),
    ("纠正一下", False, True, 0),
    ("更正一下", False, True, 0),
    ("我没说过", False, True, 0),
    ("不是我说的", False, True, 0),
    ("Actually that is wrong", False, True, 0),
    ("Incorrect", False, True, 0),
    ("That's not right", False, True, 0),
    ("轻松主要因为题目简单，不希望每次建议我先画图", False, True, 1),
    ("继续", True, True, 0),
    ("继续", False, False, 0),
])
@pytest.mark.parametrize("selection_reason", ["selected", "truncated"])
async def test_reinforcement_waits_for_followup_overlap_and_unchanged_source(
        monkeypatch, followup, mutate, selected, expected, selection_reason):
    monkeypatch.setattr(settings, "MEMORY_RECALL_DECAY_ENABLED", True)
    monkeypatch.setattr(settings, "MEMORY_SEMANTIC_ENABLED", False)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        user = User(username="recall", email="recall@eval.invalid", hashed_password="x")
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title="recall")
        memory = UserMemory(user_id=user.id, memory_key="复习约定", memory_value="先独立回答",
            category="preference", review_status="confirmed", status="active",
            created_at=NOW-timedelta(days=180), last_seen_at=NOW-timedelta(days=180),
            updated_at=NOW-timedelta(days=180))
        db.add_all([conv, memory])
        await db.flush()
        original_version = memory_document(memory).version
        source = f"memory:{memory.id}"
        decisions = [{"source": source, "version": original_version,
                      "reason": selection_reason if selected else "token_budget"}]
        db.add(ChatTurn(id="previous", user_id=user.id, conversation_id=conv.id,
            request_hash="x", status="completed", updated_at=NOW-timedelta(minutes=5),
            context_diagnostics=json.dumps({"decisions": decisions})))
        db.add(ChatMessage(conversation_id=conv.id, turn_id="previous", role="assistant",
            status="completed", content="按约定先独立回答，再看提示。"))
        await db.commit()
        assert memory.recall_count == 0
        if mutate:
            memory.memory_value = "用户已改成别的约定"
            await db.flush()
            await db.refresh(memory)
        before = memory_document(memory).version
        result = await reinforce_previous_recall(db, user.id, conv.id, "next", followup, now=NOW)
        await db.commit()
        await db.refresh(memory)
        assert len(result) == expected
        assert memory.recall_count == expected
        assert memory_document(memory).version == before
        assert memory.last_recalled_at == (NOW if expected else None)
        assert await reinforce_previous_recall(db, user.id, conv.id, "next-again", "继续", now=NOW) == []
        await db.commit()
        await db.refresh(memory)
        assert memory.recall_count == expected
    await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("value,reply,expected", [
    ("矩阵乘法复习用紫杉卡片，先独立回答再看提示",
     "上次你约定用紫杉卡片复习矩阵乘法：先独立回答再看提示。", 1),
    ("矩阵乘法复习用紫杉卡片，先独立回答再看提示",
     "按约定（memory:1）先独立回答再看提示。", 0),
    ("矩阵乘法复习用紫杉卡片，先独立回答再看提示", "我们先讨论天气吧。", 0),
    ("矩阵乘法复习用紫杉卡片，先独立回答再看提示", "请看 memory:1。", 0),
    ("矩阵乘法复习用紫杉卡片，先独立回答再看提示", None, 0),
    ("alpha gamma", "alpha and a long unrelated explanation with many extra terms", 1),
    ("alpha gamma delta", "alpha", 0),
    ("ok", "ok", 0),
    ("好", "好", 0),
    ("", "继续", 0),
])
async def test_reinforcement_requires_memory_value_overlap_not_literal_ids(monkeypatch, value, reply, expected):
    monkeypatch.setattr(settings, "MEMORY_RECALL_DECAY_ENABLED", True)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        user = User(username="overlap", email="overlap@eval.invalid", hashed_password="x")
        db.add(user)
        await db.flush()
        conv = ChatConversation(user_id=user.id, title="overlap")
        memory = UserMemory(user_id=user.id, memory_key="复习约定", memory_value=value,
            category="preference", review_status="confirmed", status="active")
        db.add_all([conv, memory])
        await db.flush()
        source = f"memory:{memory.id}"
        db.add(ChatTurn(id="previous", user_id=user.id, conversation_id=conv.id,
            request_hash="x", status="completed", updated_at=NOW-timedelta(minutes=5),
            context_diagnostics=json.dumps({"decisions": [
                {"source": source, "version": memory_document(memory).version, "reason": "selected"}]})))
        if reply is not None:
            db.add(ChatMessage(conversation_id=conv.id, turn_id="previous", role="assistant",
                status="completed", content=reply))
        await db.commit()
        result = await reinforce_previous_recall(db, user.id, conv.id, "next", "继续", now=NOW)
        await db.commit()
        await db.refresh(memory)
        assert result == ([source] if expected else [])
        assert memory.recall_count == expected
        assert memory.last_recalled_at == (NOW if expected else None)
    await engine.dispose()


@pytest.mark.asyncio
async def test_decay_only_reorders_and_never_deletes_or_rewrites_facts(monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_RECALL_DECAY_ENABLED", True)
    monkeypatch.setattr(settings, "MEMORY_SEMANTIC_ENABLED", False)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        user = User(username="ranking", email="ranking@eval.invalid", hashed_password="x")
        db.add(user); await db.flush()
        old = UserMemory(user_id=user.id, memory_key="复习", memory_value="旧偏好",
            category="preference", review_status="confirmed", status="active",
            created_at=NOW-timedelta(days=360), last_seen_at=NOW-timedelta(days=360))
        recent = UserMemory(user_id=user.id, memory_key="复习", memory_value="新偏好",
            category="preference", review_status="confirmed", status="active",
            created_at=NOW-timedelta(days=1), last_seen_at=NOW-timedelta(days=1))
        db.add_all([old, recent]); await db.commit()
        result = await select_memory_context(db, user.id, ContextRequest.from_query("复习", now=NOW))
        assert [r["id"] for r in result] == [recent.id, old.id]
        old.is_locked = True; await db.flush()
        result = await select_memory_context(db, user.id, ContextRequest.from_query("复习", now=NOW))
        assert result[0]["id"] == old.id
        assert (await db.scalars(select(UserMemory))).all() == [old, recent]
        assert old.memory_value == "旧偏好"
    await engine.dispose()


def test_continuous_experiences_use_fourteen_days_without_mutation():
    from app.services.memory_recall_service import experience_freshness_weight
    row = SimpleNamespace(occurred_at=NOW-timedelta(days=14), recorded_at=NOW, first_seen_at=NOW)
    assert experience_freshness_weight(row, NOW) == pytest.approx(.5)
    assert row.occurred_at == NOW-timedelta(days=14)
    row.occurred_at = NOW+timedelta(days=1)
    assert experience_freshness_weight(row, NOW) == 1
