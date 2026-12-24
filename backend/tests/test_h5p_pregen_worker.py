import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.ai_settings import AIProviderSetting
from app.models.h5p import H5PPackage
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers import h5p
from app.services import h5p_pregen_worker


LONG = (
    "This chapter explains important concepts that learners must understand. "
    "It contains definitions, mechanisms, and parameters that can be tested. "
) * 4


@pytest_asyncio.fixture
async def factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/pregen.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory.begin() as db:
        db.add_all([
            User(id=1, username="pregen", username_key="pregen", email="p@example.com", hashed_password="x"),
            User(id=2, username="empty", username_key="empty", email="e@example.com", hashed_password="x"),
            User(id=3, username="ready", username_key="ready", email="r@example.com", hashed_password="x"),
        ])
        db.add_all([
            AIProviderSetting(user_id=2, provider_name="deepseek", display_name="DeepSeek", model="", enabled=True, is_active=True),
            AIProviderSetting(user_id=3, provider_name="cpa", display_name="CPA", model="deepseek/deepseek-v4.1-flash", enabled=True, is_active=True),
        ])
        content = "\n\n".join(
            f"第{i}章 C{i}\n\n{long}" for i, long in [(1, LONG), (2, LONG), (3, LONG)]
        )
        db.add(Material(id=10, user_id=1, title="Book", content=content))
        db.add_all([
            Chapter(id=101, material_id=10, title="C1", content="", order_index=1),
            Chapter(id=102, material_id=10, title="C2", content="", order_index=2),
            Chapter(id=103, material_id=10, title="C3", content="", order_index=3),
        ])
    yield session_factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_pregen_stops_at_token_cap(factory, monkeypatch):
    calls = []

    async def fake_get_provider(db, user_id):
        return object(), ""

    async def fake_generate(provider, language, title, body, **kwargs):
        calls.append(title)
        return {"intro": "x", "questions": []}, None, False, 15000

    async def fake_close(provider):
        return None

    monkeypatch.setattr(h5p, "_get_provider", fake_get_provider)
    monkeypatch.setattr(h5p, "_generate_h5p_content_with_quality", fake_generate)
    monkeypatch.setattr(h5p, "_close_provider", fake_close)

    result = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=5,
        max_tokens=30000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
    )

    assert result["generated"] == 2
    assert result["tokens_used"] == 30000
    assert result["reason"] == "max_tokens"
    assert calls == ["C1", "C2"]

    async with factory() as db:
        rows = (await db.execute(__import__("sqlalchemy").select(H5PPackage))).scalars().all()
        assert len(rows) == 2


@pytest.mark.asyncio
async def test_pregen_stops_at_chapter_cap(factory, monkeypatch):
    async def fake_get_provider(db, user_id):
        return object(), ""

    async def fake_generate(provider, language, title, body, **kwargs):
        return {"intro": "x", "questions": []}, None, False, 1000

    async def fake_close(provider):
        return None

    monkeypatch.setattr(h5p, "_get_provider", fake_get_provider)
    monkeypatch.setattr(h5p, "_generate_h5p_content_with_quality", fake_generate)
    monkeypatch.setattr(h5p, "_close_provider", fake_close)

    result = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=1,
        max_tokens=30000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
    )

    assert result["generated"] == 1
    assert result["reason"] == "max_chapters"


@pytest.mark.asyncio
async def test_active_users_skips_empty_model(factory):
    assert await h5p_pregen_worker._active_user_ids(factory) == [3]


@pytest.mark.asyncio
async def test_pregen_counts_failed_attempt_tokens(factory, monkeypatch):
    from fastapi import HTTPException

    async def fake_get_provider(db, user_id):
        return object(), ""

    async def fake_generate(provider, language, title, body, **kwargs):
        sink = kwargs.get("usage_sink")
        if sink is not None:
            sink["tokens"] = 7000
        raise HTTPException(status_code=503, detail="互动课件生成失败")

    async def fake_close(provider):
        return None

    monkeypatch.setattr(h5p, "_get_provider", fake_get_provider)
    monkeypatch.setattr(h5p, "_generate_h5p_content_with_quality", fake_generate)
    monkeypatch.setattr(h5p, "_close_provider", fake_close)

    result = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=2,
        max_tokens=40000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
    )

    assert result["generated"] == 0
    assert result["failed"] == 3
    # 每次失败尝试的 token 也计入每日上限
    assert result["tokens_used"] == 21000


@pytest.mark.asyncio
async def test_failed_chapter_cools_down_then_retries(factory, monkeypatch):
    from datetime import datetime, timedelta, timezone

    async def fake_get_provider(db, user_id):
        return object(), ""

    async def fake_generate(provider, language, title, body, **kwargs):
        raise RuntimeError("bad json")

    async def fake_close(provider):
        return None

    monkeypatch.setattr(h5p, "_get_provider", fake_get_provider)
    monkeypatch.setattr(h5p, "_generate_h5p_content_with_quality", fake_generate)
    monkeypatch.setattr(h5p, "_close_provider", fake_close)

    day1 = datetime(2026, 12, 24, 4, 5, tzinfo=timezone(timedelta(hours=8)))
    first = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=1,
        max_tokens=40000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
        now=day1,
    )
    assert first["failed"] == 3

    # 冷却期内不再尝试这些失败章节
    second = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=1,
        max_tokens=40000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
        now=day1 + timedelta(hours=12),
    )
    assert second["failed"] == 0
    assert second["chapters_seen"] == 0
    assert second["reason"] == "cooldown"

    # 冷却期结束后重新尝试
    third = await h5p_pregen_worker._run_for_user(
        factory,
        1,
        max_chapters=1,
        max_tokens=40000,
        generation_max_tokens=2600,
        eval_max_tokens=600,
        now=day1 + timedelta(hours=25),
    )
    assert third["failed"] == 3

