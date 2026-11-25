from copy import deepcopy
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.coach import CoachPreference
from app.models.coach_persona import CoachPersona
from app.models.user import User
from app.services.account_data_graph import audit_ownership, OwnershipError
from app.services.coach_persona_service import (
    COACH_SAFETY_RULES, DEFAULT_PERSONA_ID, PERSONA_PRIORITY, PRESETS, WRITING_GUIDANCE,
    append_context_then_persona, build_coach_persona_prompt, ensure_preset_personas,
    list_coach_personas, render_persona_block, resolve_coach_persona,
)
from app.services.coach_preference_service import get_or_create_coach_preferences, update_coach_preferences


@pytest_asyncio.fixture
async def world():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as db:
        a = User(username="persona-a", email="persona-a@eval.invalid", hashed_password="x")
        b = User(username="persona-b", email="persona-b@eval.invalid", hashed_password="x")
        db.add_all([a, b])
        await db.commit()
        async def override():
            try:
                yield db
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        app.dependency_overrides[get_db] = override
        yield SimpleNamespace(db=db, a=a, b=b)
        app.dependency_overrides.pop(get_db, None)
    await engine.dispose()


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
@pytest.mark.parametrize("preset", list(PRESETS))
def test_three_bilingual_presets_have_voice_material_and_shared_guardrails(locale, preset):
    row = PRESETS[preset]
    card = row["card"]["locales"][locale]
    assert card["identity"] and card["self_address"] and card["user_address"]
    assert 3 <= len(card["tones"]) <= 5
    assert len(card["examples"]) == 2
    text = render_persona_block(row, locale=locale)
    assert PERSONA_PRIORITY in text
    assert text.endswith(WRITING_GUIDANCE[locale])
    assert card["identity"] in text
    assert "reference_only" in text
    assert "AI" in text


@pytest.mark.parametrize("purpose", ["grading", "question_generation", "evaluation", "tool_json", "digest"])
def test_persona_never_enters_structured_output_purposes(purpose):
    assert render_persona_block(PRESETS[DEFAULT_PERSONA_ID], purpose=purpose) == ""


@pytest.mark.asyncio
async def test_default_and_switch_are_durable_without_touching_other_preferences(world):
    db, user = world.db, world.a
    initial = await get_or_create_coach_preferences(db, user.id)
    assert initial["persona_id"] == DEFAULT_PERSONA_ID
    original = await update_coach_preferences(db, user.id, {"max_nudges_per_day": 2, "enabled": False})
    for persona_id in PRESETS:
        changed = await update_coach_preferences(db, user.id, {"persona_id": persona_id})
        await db.commit()
        assert changed["persona_id"] == persona_id
        assert changed["enabled"] is False
        assert changed["max_nudges_per_day"] == original["max_nudges_per_day"]
        prompt = await build_coach_persona_prompt(db, user.id, locale="en-US")
        assert PRESETS[persona_id]["card"]["locales"]["en-US"]["identity"] in prompt
    reset = await update_coach_preferences(db, user.id, {"persona_id": None})
    assert reset["persona_id"] == DEFAULT_PERSONA_ID
    assert len((await db.scalars(select(CoachPersona))).all()) == 3


@pytest.mark.asyncio
async def test_private_rejected_and_unknown_personas_are_inaccessible_and_safe_fallback(world):
    db = world.db
    await ensure_preset_personas(db)
    card = deepcopy(PRESETS[DEFAULT_PERSONA_ID]["card"])
    card["locales"]["zh-CN"]["identity"] = "其他账户私有人格秘密"
    db.add_all([
        CoachPersona(id="foreign-card", user_id=world.b.id, source="custom", name="foreign", card=card),
        CoachPersona(id="rejected-card", user_id=world.a.id, source="imported", name="rejected",
                     card=card, status="rejected"),
    ])
    await db.commit()
    visible = await list_coach_personas(db, world.a.id)
    assert {row["id"] for row in visible} == set(PRESETS)
    for persona_id in ("foreign-card", "rejected-card", "missing"):
        with pytest.raises(ValueError, match="不存在或不可用"):
            await update_coach_preferences(db, world.a.id, {"persona_id": persona_id})
        selected = await resolve_coach_persona(db, world.a.id, persona_id)
        assert selected["id"] == DEFAULT_PERSONA_ID
    assert "其他账户私有人格秘密" not in await build_coach_persona_prompt(db, world.a.id)


@pytest.mark.asyncio
async def test_api_lists_localized_presets_and_validates_selection(world):
    headers = {"Authorization": "Bearer " + create_access_token({"sub": str(world.a.id)}),
               "X-Mnemox-Locale": "en-US"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/coach/personas")).status_code == 401
        response = await client.get("/api/coach/personas", headers=headers)
        assert response.status_code == 200
        cards = response.json()
        assert [card["name"] for card in cards] == ["Kind mentor", "Tough-love coach", "Calm tutor"]
        assert [card["id"] for card in cards if card["active"]] == [DEFAULT_PERSONA_ID]
        switched = await client.patch("/api/coach/preferences", headers=headers,
                                      json={"persona_id": "tough-love"})
        assert switched.status_code == 200
        assert switched.json()["persona_id"] == "tough-love"
        response = await client.get("/api/coach/personas", headers=headers)
        assert [row["id"] for row in response.json() if row["active"]] == ["tough-love"]
        assert (await client.patch("/api/coach/preferences", headers=headers,
                                   json={"persona_id": "missing"})).status_code == 422


@pytest.mark.asyncio
async def test_u3_shared_presets_are_allowed_but_foreign_private_links_fail_closed(world):
    await update_coach_preferences(world.db, world.a.id, {"persona_id": "calm-tutor"})
    await world.db.commit()
    report = await audit_ownership(world.db, world.a.id)
    assert report["coach_preferences"]["rows_for_user"] == 1
    assert report["coach_personas"]["rows_for_user"] == 0
    world.db.add(CoachPersona(id="private-b", user_id=world.b.id, source="custom",
                             name="B", card=deepcopy(PRESETS[DEFAULT_PERSONA_ID]["card"])))
    await world.db.flush()
    pref = await world.db.get(CoachPreference, world.a.id)
    pref.persona_id = "private-b"  # Simulate corrupt stored data, bypassing the API.
    await world.db.flush()
    with pytest.raises(OwnershipError):
        await audit_ownership(world.db, world.a.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["quiz", "feynman", "socratic", "explain"])
async def test_other_chat_modes_do_not_get_persona(world, mode):
    assert await build_coach_persona_prompt(world.db, world.a.id, chat_mode=mode) == ""


def test_context_compaction_and_memory_remain_before_budgeted_persona():
    from app.ai.model_profile import resolve_profile
    from app.routers.chat import _finalize_chat_context
    from app.services.context_builder import ContextBuilder
    from app.services.coach_chat_store import plan_context_budget

    voice = render_persona_block(PRESETS["tough-love"])
    base = COACH_SAFETY_RULES + "\n教学原则：先给提示\n自定义教学指引"
    fixed = base + voice
    digest = "\n较早对话摘要：用户在练终止条件"
    builder = ContextBuilder()
    builder.add("memory:fixture", "memory", {"value": "先独立回答再看提示"}, priority=100)
    provider = SimpleNamespace(base_url="https://eval.invalid/v1", model="gpt-6-luna",
        max_context_tokens=32000, max_output_tokens=1000,
        model_profile=resolve_profile("https://eval.invalid/v1", "gpt-6-luna",
                                      user={"context_window": 32000}))
    messages = [{"role": "user", "content": "继续学习"}]
    plan = plan_context_budget(provider, fixed, messages[-1])
    without_voice = plan_context_budget(provider, base, messages[-1])
    assert plan.extras_cap <= without_voice.extras_cap
    result, _, _ = _finalize_chat_context(fixed + digest, messages, provider, builder.build(),
                                           persona_prompt=voice)
    assert result.startswith(COACH_SAFETY_RULES)
    assert result.endswith(voice)
    assert result.index("教学原则") < result.index("较早对话摘要") < result.index("先独立回答再看提示") < result.index("【教练人格")
    assert result.count(voice) == 1
    assert append_context_then_persona(base, "", "") == base


def test_writing_guidance_hides_implementation_jargon_without_censoring_learning_topics():
    voice = render_persona_block(PRESETS[DEFAULT_PERSONA_ID])
    source = "请解释 SQL 的 JOIN，以及 backend 这个英语单词。"
    combined = append_context_then_persona(source, "引用：reference_only", voice)
    assert source in combined
    assert "引用：reference_only" in combined
    assert "这部分记录可能不完整" in voice
    assert "用户正在学的内容" in voice
