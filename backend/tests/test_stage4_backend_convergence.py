"""Stage 4 regressions: read-only legacy planning and canonical AI routes."""
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import models  # noqa: F401
from app.agents.base import AgentRunContext
from app.agents.manager import AgentManager
from app.agents.study_plan_agent import StudyPlanAgent
from app.ai.factory import AIProviderFactory, SCENARIO_ALIASES
from app.database import Base
from app.models.ai_routing import AIRoutingSetting
from app.models.ai_settings import AIProviderSetting
from app.models.goal import Goal, Task
from app.models.user import User
from app.routers.ai_settings import ROUTING_SCENARIOS
from app.routers.chat import _resolve_materials_and_build_prompt
from app.services.context_builder import ContextBuilder
from app.services.context_policy import ContextRequest
from app.services.understanding_runtime import ANALYSIS_ERRORS
from app.services.user_today import user_today
from app.utils.secret_crypto import encrypt_secret


@pytest_asyncio.fixture
async def db():
    # No app database connection, real credentials or external requests.
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add_all([User(id=i, username=f"u{i}", email=f"u{i}@example.test",
                              hashed_password="test") for i in (1, 2)])
        await session.commit()
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_study_plan_proposal_survives_manager_commit_without_task_write(db):
    db.add_all([Goal(id=1, user_id=1, title="owner goal"),
                Goal(id=2, user_id=2, title="other goal")])
    await db.commit()
    local_day = date(2026, 11, 28)
    with patch("app.agents.study_plan_agent.user_today", AsyncMock(return_value=local_day)) as today:
        result = await AgentManager().trigger(db, 1, "study_plan")
    today.assert_awaited_once_with(db, 1)
    data = result["result"]["data"]
    assert data["created_task"] is None
    assert data["proposed_task"]["goal_id"] == 1
    assert data["proposed_task"]["planned_date"] == "2026-11-28"
    assert result["result"]["actions"] == [{"type": "propose_task",
        "task": data["proposed_task"], "requires_confirmation": True}]
    assert await db.scalar(select(func.count(Task.id))) == 0
    assert await db.scalar(select(func.count(Goal.id))) == 2


@pytest.mark.asyncio
async def test_study_plan_existing_local_day_task_and_no_goal_are_read_only(db):
    day = date(2026, 11, 28)
    db.add_all([Goal(id=1, user_id=1, title="mine"), Goal(id=2, user_id=2, title="theirs")])
    await db.flush()
    db.add_all([Task(goal_id=1, title="local day", planned_date=day),
                Task(goal_id=2, title="other user", planned_date=day)])
    await db.commit()
    with patch("app.agents.study_plan_agent.user_today", AsyncMock(return_value=day)):
        result = await StudyPlanAgent().run(AgentRunContext(db=db, user_id=1))
        assert result.data["today_task_count"] == 1
        assert result.data["proposed_task"] is None
        assert "local day" in result.actions[0]["title"]
        await db.delete(await db.get(Goal, 1))
        await db.commit()
        result = await StudyPlanAgent().run(AgentRunContext(db=db, user_id=1))
        assert result.data["active_goal_count"] == 0
        assert result.actions[0]["route"] == "/goals"
        assert not db.new and not db.dirty


@pytest.mark.asyncio
async def test_local_day_helper_crosses_utc_boundary(db):
    with patch("app.services.user_today.resolve_analysis_time_zone",
               AsyncMock(return_value=("America/Los_Angeles", "test"))):
        assert await user_today(db, 1, now=datetime(2026, 11, 29, 1)) == date(2026, 11, 28)


def test_all_aliases_target_real_settings_and_understanding_guidance():
    assert set(SCENARIO_ALIASES.values()) <= ROUTING_SCENARIOS.keys()
    assert not (SCENARIO_ALIASES.keys() & ROUTING_SCENARIOS.keys())
    assert "主对话" in ANALYSIS_ERRORS["understanding_ai_configuration_required"]
    assert "Coach 提供商" not in ANALYSIS_ERRORS["understanding_ai_configuration_required"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", [*SCENARIO_ALIASES, *ROUTING_SCENARIOS])
async def test_alias_and_canonical_routes_use_owner_connection_and_pinned_model(db, scenario):
    canonical = SCENARIO_ALIASES.get(scenario, scenario)
    for owner in (1, 2):
        db.add(AIProviderSetting(user_id=owner, provider_name="routed", display_name="route",
            api_key=encrypt_secret("synthetic-test-key"), credential_source="user", model="base",
            base_url="https://example.test/v1", is_active=False))
        db.add(AIRoutingSetting(user_id=owner, scenario=canonical, provider_name="routed",
                               model=f"owner-{owner}-pinned"))
    db.add(AIProviderSetting(user_id=1, provider_name="default", display_name="default",
        api_key=encrypt_secret("synthetic-test-key"), credential_source="user", model="fallback",
        base_url="https://example.test/v1", is_active=True))
    await db.commit()
    with patch("app.utils.outbound_url.validate_ai_provider_url",
               AsyncMock(return_value="https://example.test/v1")):
        provider = await AIProviderFactory.create_provider(db=db, user_id=1, scenario=scenario)
        assert provider.model == "owner-1-pinned"
        assert provider.provider_name == "routed"
        model_override = await AIProviderFactory.create_provider(db=db, user_id=1,
            scenario=scenario, model="explicit-model")
        assert model_override.model == "explicit-model"
        assert model_override.provider_name == "routed"
        # Explicit provider and model always take precedence over scene routing.
        explicit = await AIProviderFactory.create_provider(db=db, user_id=1, scenario=scenario,
                                                           provider_name="default", model="explicit")
        assert explicit.model == "explicit"
        assert explicit.provider_name == "default"


@pytest.mark.asyncio
async def test_stale_scenario_route_model_falls_back_to_connection_default(db):
    db.add(AIRoutingSetting(user_id=1, scenario="chat_main", provider_name="routed",
                            model="removed-model"))
    db.add(AIProviderSetting(user_id=1, provider_name="routed", display_name="route",
        api_key=encrypt_secret("synthetic-test-key"), credential_source="user", model="good-model",
        available_models='["good-model"]', base_url="https://example.test/v1", is_active=True))
    await db.commit()
    with patch("app.utils.outbound_url.validate_ai_provider_url",
               AsyncMock(return_value="https://example.test/v1")):
        provider = await AIProviderFactory.create_provider(db=db, user_id=1, scenario="chat_main")
    assert (provider.provider_name, provider.model) == ("routed", "good-model")


@pytest.mark.asyncio
@pytest.mark.parametrize("route_kind", ["missing", "follow_default", "disabled"])
async def test_alias_preserves_default_and_disabled_connection_behavior(db, route_kind):
    db.add(AIProviderSetting(user_id=1, provider_name="default", display_name="default",
        api_key=encrypt_secret("synthetic-test-key"), credential_source="user", model="fallback",
        base_url="https://example.test/v1", is_active=True))
    if route_kind != "missing":
        db.add(AIRoutingSetting(user_id=1, scenario="chat_main",
            provider_name="blocked" if route_kind == "disabled" else None))
    if route_kind == "disabled":
        db.add(AIProviderSetting(user_id=1, provider_name="blocked", display_name="blocked",
            enabled=False, model="must-not-fall-back", credential_source="user"))
    await db.commit()
    with patch("app.utils.outbound_url.validate_ai_provider_url",
               AsyncMock(return_value="https://example.test/v1")):
        if route_kind == "disabled":
            with pytest.raises(ValueError, match="已禁用"):
                await AIProviderFactory.create_provider(db=db, user_id=1, scenario="coach")
        else:
            provider = await AIProviderFactory.create_provider(db=db, user_id=1, scenario="coach")
            assert provider.provider_name == "default"
            assert provider.model == "fallback"


@pytest.mark.asyncio
@pytest.mark.parametrize("shared", [True, False])
async def test_prompt_only_builds_bundle_when_it_owns_context(db, shared):
    builder = ContextBuilder()
    with (
        patch("app.services.chat_prompt_assembly.ContextBuilder", return_value=builder),
        patch.object(builder, "build", wraps=builder.build) as build,
        patch("app.services.chat_prompt_assembly._detect_materials_from_message", AsyncMock(return_value=[])),
        patch("app.services.chat_prompt_assembly._build_system_prompt_with_rag", AsyncMock(return_value="base")),
        patch("app.services.coach_action_service.silent_prep_context", AsyncMock(return_value="")),
        patch("app.services.profile_service.get_or_compute_profile", AsyncMock(return_value={})),
        patch("app.services.profile_service.build_profile_prompt_snippet", return_value=""),
        patch("app.services.agent_service.build_agent_brief", AsyncMock(return_value={})),
        patch("app.services.agent_service.build_agent_prompt_snippet", return_value=""),
        patch("app.services.chat_prompt_assembly.build_learning_session_context", AsyncMock(return_value={"context_version": 1})),
        patch("app.services.chat_prompt_assembly.request_for_user", AsyncMock(return_value=ContextRequest.from_query("hello"))),
        patch("app.services.chat_prompt_assembly.add_personal_context", AsyncMock()),
        patch("app.services.coach_persona_service.build_coach_persona_prompt", AsyncMock(return_value="")),
    ):
        await _resolve_materials_and_build_prompt(message="hello", manual_ids=[], conversation_id=None,
            db=db, user_id=1, context_builder=builder if shared else None)
    assert build.call_count == (0 if shared else 1)
