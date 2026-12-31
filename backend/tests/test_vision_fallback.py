"""Tests for modern vision capability rules, vision fallback chain, and honest degradation."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.model_profile import model_supports_images
from app.ai.recommended_models import DEFAULT_VISION_FALLBACK_MODEL
from app.database import Base
from app.models.ai_routing import AIRoutingSetting
from app.models.ai_settings import AIProviderSetting
from app.models.user import User
from app.services.vision_fallback_service import (
    VisionFallbackUnavailableError,
    describe_images_with_fallback,
    resolve_vision_fallback_provider,
)
from app.utils.secret_crypto import encrypt_secret


def test_modern_vision_capabilities_drop_legacy_models():
    assert DEFAULT_VISION_FALLBACK_MODEL == "gpt-6.2-sol"
    # Modern multimodal models
    for model in ("gpt-6.2-sol", "gpt-6.2", "gpt-5.1", "gemini-3.8-flash", "claude-sonnet-5-5", "qwen3-vl-plus"):
        assert model_supports_images(model) is True, model
    # Pure text & retired legacy models
    for model in ("deepseek-v4.1-flash", "deepseek-flash", "deepseek-v4-pro", "gpt-4o", "o3-mini", "claude-3-opus-20240229"):
        assert model_supports_images(model) is False, model


@pytest.mark.asyncio
async def test_vision_fallback_custom_priority_default_and_honest_degradation(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "vision_fb.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        maker = async_sessionmaker(engine, expire_on_commit=False)

        async with maker() as db:
            user = User(username="vf_user", email="vf@test.invalid", hashed_password="h")
            db.add(user)
            await db.flush()
            uid = int(user.id)

            # 1) User only has DeepSeek official endpoint (text-only) -> no valid fallback -> honest degradation
            db.add(AIProviderSetting(
                user_id=uid,
                provider_name="deepseek",
                display_name="DeepSeek",
                api_protocol="chat_completions",
                base_url="https://api.deepseek.com/v1",
                api_key=encrypt_secret("sk-deepseek-test"),
                credential_source="user",
                model="deepseek-v4.1-flash",
                enabled=True,
                is_active=True,
            ))
            await db.commit()

            with pytest.raises(VisionFallbackUnavailableError):
                await resolve_vision_fallback_provider(db, uid, primary_provider_name="deepseek")

            res_missing = await describe_images_with_fallback(
                db,
                uid,
                [{"data_url": "data:image/png;base64,iVBORw0KGgo=", "label": "题图"}],
                primary_model="deepseek-v4.1-flash",
                primary_provider_name="deepseek",
            )
            assert res_missing.ok is False
            assert "严禁" in res_missing.notice and "编造" in res_missing.notice
            assert "deepseek-v4.1-flash" in res_missing.notice

            # 2) Add OpenAI provider without custom vision_fallback route -> defaults to gpt-6.2-sol
            db.add(AIProviderSetting(
                user_id=uid,
                provider_name="openai",
                display_name="OpenAI",
                api_protocol="responses",
                base_url="https://api.openai.com/v1",
                api_key=encrypt_secret("sk-openai-test"),
                credential_source="user",
                model="gpt-6.2",
                enabled=True,
                is_active=False,
            ))
            await db.commit()

            with patch("app.utils.outbound_url.validate_ai_provider_url", AsyncMock(side_effect=lambda u: u)):
                prov, used_custom = await resolve_vision_fallback_provider(db, uid, primary_provider_name="deepseek")
                assert used_custom is False
                assert prov.model == "gpt-6.2-sol"
                await prov.aclose()

                # 3) Custom vision_fallback route takes priority over default gpt-6.2-sol
                db.add(AIProviderSetting(
                    user_id=uid,
                    provider_name="gemini",
                    display_name="Gemini",
                    api_protocol="gemini_generate_content",
                    base_url="",
                    api_key=encrypt_secret("gm-test-key"),
                    credential_source="user",
                    model="gemini-3.8-flash",
                    enabled=True,
                    is_active=False,
                ))
                db.add(AIRoutingSetting(
                    user_id=uid,
                    scenario="vision_fallback",
                    provider_name="gemini",
                    model="gemini-3.8-flash",
                ))
                await db.commit()

                prov2, used_custom2 = await resolve_vision_fallback_provider(db, uid, primary_provider_name="deepseek")
                assert used_custom2 is True
                assert prov2.model == "gemini-3.8-flash"
                await prov2.aclose()

                # 4) Misconfigured custom text-only fallback -> fails honestly without fabricating
                route = await db.get(AIRoutingSetting, (await db.scalar(
                    __import__("sqlalchemy").select(AIRoutingSetting.id).where(
                        AIRoutingSetting.user_id == uid, AIRoutingSetting.scenario == "vision_fallback"
                    )
                )))
                route.provider_name = "deepseek"
                route.model = "deepseek-v4.1-flash"
                await db.commit()

                res_bad = await describe_images_with_fallback(
                    db,
                    uid,
                    [{"data_url": "data:image/png;base64,iVBORw0KGgo="}],
                    primary_model="deepseek-v4.1-flash",
                    primary_provider_name="deepseek",
                )
                assert res_bad.ok is False
                assert "不支持图像输入" in (res_bad.error_reason or "")
                assert "严禁" in res_bad.notice
    finally:
        await engine.dispose()