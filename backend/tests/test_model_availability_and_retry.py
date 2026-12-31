"""Regression tests for per-model availability persistence and chat failure metadata."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from alembic import command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _alembic_config
from app.models.ai_model_preference import AIModelPreference
from app.models.ai_settings import AIProviderSetting
from app.models.user import User
from app.routers.ai_settings import (
    ModelSearchRequest,
    ProviderConnectionRequest,
    ProviderUpdate,
    list_providers,
    search_provider_models,
    test_provider as run_test_provider,
    update_provider,
)
from app.routers.chat import ChatRequest, chat_send
from app.services.model_availability_service import should_mark_model_unavailable
from app.utils.ai_errors import classify_ai_failure
from app.utils.secret_crypto import encrypt_secret


def _http_error(status: int, error_body: dict) -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://relay.example/v1/chat/completions")
    res = httpx.Response(status, request=req, json={"error": error_body})
    return httpx.HTTPStatusError("upstream error", request=req, response=res)


class ModelAvailabilityClassificationTests(unittest.TestCase):
    def test_classify_model_unavailable_variants_and_empty_response(self):
        for body in (
            {"code": "model_not_available", "message": "model is not available"},
            {"message": "No available channel for model gemini-4-neon-xhigh"},
            {"message": "Unsupported model requested"},
            {"message": "当前分组无可用渠道"},
        ):
            failure = classify_ai_failure(_http_error(400, body))
            self.assertEqual(failure.code, "model_not_found")
            self.assertTrue(should_mark_model_unavailable(failure.code, explicit_test=False))

        empty_failure = classify_ai_failure(ValueError("供应商没有返回回复内容，请重试"))
        self.assertEqual(empty_failure.code, "empty_response")
        self.assertTrue(should_mark_model_unavailable(empty_failure.code, explicit_test=False))

    def test_transient_and_account_errors_do_not_dim_models(self):
        for code in ("rate_limit", "provider_timeout", "provider_network", "provider_unavailable", "invalid_api_key", "insufficient_quota"):
            self.assertFalse(should_mark_model_unavailable(code, explicit_test=False))
            self.assertFalse(should_mark_model_unavailable(code, explicit_test=True))


class ModelAvailabilityPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "availability.db"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        self.db = self.Session()
        self.user = User(username="avail_tester", email="avail@example.com", hashed_password="hash")
        self.db.add(self.user)
        await self.db.flush()
        self.provider_row = AIProviderSetting(
            user_id=self.user.id,
            provider_name="xyleisure",
            display_name="XY Relay",
            api_protocol="chat_completions",
            api_key=encrypt_secret("sk-user-test-key"),
            credential_source="user",
            base_url="https://relay.example/v1",
            model="gemini-4-neon-xhigh",
            available_models=json.dumps(["gemini-4-neon-xhigh", "gemini-4-neon"]),
            is_active=True,
            enabled=True,
        )
        self.db.add(self.provider_row)
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_provider_test_persists_unavailable_and_recovers_on_success(self):
        failing_adapter = SimpleNamespace(
            chat=AsyncMock(side_effect=_http_error(404, {"code": "model_not_found", "message": "not found"})),
        )
        rate_limited_adapter = SimpleNamespace(
            chat=AsyncMock(side_effect=_http_error(429, {"type": "rate_limit_error"})),
        )
        healthy_adapter = SimpleNamespace(chat=AsyncMock(return_value="ok"))

        with patch("app.routers.ai_settings.validate_ai_provider_url", new=AsyncMock(return_value="https://relay.example/v1")):
            with patch("app.ai.factory.AIProviderFactory.create_provider_from_settings", return_value=failing_adapter):
                res = await run_test_provider(
                    "xyleisure",
                    ProviderConnectionRequest(model="gemini-4-neon-xhigh"),
                    db=self.db,
                    current_user=self.user,
                )
            self.assertFalse(res.success)
            self.assertEqual(res.code, "model_not_found")

            with patch("app.ai.factory.AIProviderFactory.create_provider_from_settings", return_value=rate_limited_adapter):
                rate_res = await run_test_provider(
                    "xyleisure",
                    ProviderConnectionRequest(model="gemini-4-neon"),
                    db=self.db,
                    current_user=self.user,
                )
            self.assertFalse(rate_res.success)

            providers = await list_providers(db=self.db, current_user=self.user)
            relay = next(p for p in providers if p.provider_name == "xyleisure")
            self.assertIn("gemini-4-neon-xhigh", relay.model_statuses)
            self.assertEqual(relay.model_statuses["gemini-4-neon-xhigh"].status, "unavailable")
            self.assertEqual(relay.model_statuses["gemini-4-neon-xhigh"].reason, "model_not_found")
            self.assertNotIn("gemini-4-neon", relay.model_statuses)

            with patch("app.ai.factory.AIProviderFactory.create_provider_from_settings", return_value=healthy_adapter):
                ok_res = await run_test_provider(
                    "xyleisure",
                    ProviderConnectionRequest(model="gemini-4-neon-xhigh"),
                    db=self.db,
                    current_user=self.user,
                )
            self.assertTrue(ok_res.success)
            providers = await list_providers(db=self.db, current_user=self.user)
            relay = next(p for p in providers if p.provider_name == "xyleisure")
            self.assertEqual(relay.model_statuses["gemini-4-neon-xhigh"].status, "available")
            self.assertIsNone(relay.model_statuses["gemini-4-neon-xhigh"].reason)

    async def test_catalog_search_dims_missing_upstream_models_but_ignores_fallback(self):
        async def fake_catalog(_proto, _key, _url, _hint, *, metadata_out=None, used_fallback_out=None):
            return ["gemini-4-neon"]

        async def fake_fallback(_proto, _key, _url, _hint, *, metadata_out=None, used_fallback_out=None):
            if used_fallback_out is not None:
                used_fallback_out["used"] = True
            return ["gemini-4-neon-xhigh"]

        with patch("app.routers.ai_settings.validate_ai_provider_url", new=AsyncMock(return_value="https://relay.example/v1")):
            # Proxy fallback must NOT mark other saved models unavailable.
            with patch("app.routers.ai_settings._fetch_model_catalog", side_effect=fake_fallback):
                await search_provider_models("xyleisure", ModelSearchRequest(), db=self.db, current_user=self.user)
            providers = await list_providers(db=self.db, current_user=self.user)
            relay = next(p for p in providers if p.provider_name == "xyleisure")
            self.assertEqual(relay.model_statuses, {})

            # Authoritative catalog omitting gemini-4-neon-xhigh marks it unavailable.
            with patch("app.routers.ai_settings._fetch_model_catalog", side_effect=fake_catalog):
                await search_provider_models("xyleisure", ModelSearchRequest(), db=self.db, current_user=self.user)
            providers = await list_providers(db=self.db, current_user=self.user)
            relay = next(p for p in providers if p.provider_name == "xyleisure")
            self.assertEqual(relay.model_statuses["gemini-4-neon-xhigh"].status, "unavailable")
            self.assertEqual(relay.model_statuses["gemini-4-neon-xhigh"].reason, "upstream_missing")
            self.assertNotIn("gemini-4-neon", relay.model_statuses)

            # Reappearing in catalog clears upstream_missing.
            async def restored_catalog(_proto, _key, _url, _hint, *, metadata_out=None, used_fallback_out=None):
                return ["gemini-4-neon-xhigh", "gemini-4-neon"]

            with patch("app.routers.ai_settings._fetch_model_catalog", side_effect=restored_catalog):
                await search_provider_models("xyleisure", ModelSearchRequest(), db=self.db, current_user=self.user)
            providers = await list_providers(db=self.db, current_user=self.user)
            relay = next(p for p in providers if p.provider_name == "xyleisure")
            self.assertNotIn("gemini-4-neon-xhigh", relay.model_statuses)

    async def test_update_provider_clears_availability_on_url_change_preserving_limits(self):
        self.db.add(AIModelPreference(
            user_id=self.user.id,
            provider_name="xyleisure",
            model="gemini-4-neon-xhigh",
            max_context_tokens=200000,
            max_output_tokens=32000,
            availability_status="unavailable",
            availability_reason="model_not_found",
        ))
        await self.db.commit()

        with patch("app.routers.ai_settings.validate_ai_provider_url", new=AsyncMock(return_value="https://new-relay.example/v1")):
            updated = await update_provider(
                "xyleisure",
                ProviderUpdate(base_url="https://new-relay.example/v1", api_key="sk-new-key"),
                db=self.db,
                current_user=self.user,
            )
        self.assertEqual(updated.model_statuses, {})
        self.assertEqual(updated.model_limits["gemini-4-neon-xhigh"].max_context_tokens, 200000)

    async def test_chat_stream_error_emits_provider_and_model_and_records_unavailability(self):
        class BrokenStreamProvider:
            provider_name = "xyleisure"
            model = "gemini-4-neon-xhigh"
            api_protocol = "chat_completions"
            base_url = "https://relay.example/v1"
            codec = None
            last_response_truncated = False

            def supports_tool_calling(self):
                return False

            async def chat_stream(self, *args, **kwargs):
                raise _http_error(404, {"code": "model_not_found", "message": "model gone"})
                yield ""  # pragma: no cover

            async def close(self):
                return None

        async def _collect(response):
            chunks = []
            async for chunk in response.body_iterator:
                chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)
            return "".join(chunks)

        user_id = int(self.user.id)
        with (
            patch("app.database.async_session_maker", self.Session),
            patch("app.routers.chat.AIProviderFactory.create_provider", new=AsyncMock(return_value=BrokenStreamProvider())),
            patch("app.routers.chat.save_chat_progress", new=AsyncMock(return_value=None)),
        ):
            resp = await chat_send(
                ChatRequest(message="hello", provider_name="xyleisure", model="gemini-4-neon-xhigh"),
                db=self.db,
                current_user=self.user,
                request=None,
            )
            raw = await _collect(resp)

        error_frames = [
            json.loads(line[5:].strip())
            for line in raw.splitlines()
            if line.startswith("data:") and '"error"' in line
        ]
        self.assertEqual(len(error_frames), 1)
        self.assertEqual(error_frames[0]["provider_name"], "xyleisure")
        self.assertEqual(error_frames[0]["model"], "gemini-4-neon-xhigh")
        self.assertEqual(error_frames[0]["code"], "model_not_found")

        async with self.Session() as check_db:
            pref = await check_db.scalar(select(AIModelPreference).where(
                AIModelPreference.user_id == user_id,
                AIModelPreference.provider_name == "xyleisure",
                AIModelPreference.model == "gemini-4-neon-xhigh",
            ))
            self.assertIsNotNone(pref)
            self.assertEqual(pref.availability_status, "unavailable")
            self.assertEqual(pref.availability_reason, "model_not_found")

        # When the model later succeeds in chat, its unavailable marker automatically clears.
        class RecoveredStreamProvider(BrokenStreamProvider):
            async def chat_stream(self, *args, **kwargs):
                yield "恢复正常了"

        fresh_user = SimpleNamespace(id=user_id)
        with (
            patch("app.database.async_session_maker", self.Session),
            patch("app.routers.chat.AIProviderFactory.create_provider", new=AsyncMock(return_value=RecoveredStreamProvider())),
            patch("app.routers.chat.save_chat_progress", new=AsyncMock(return_value=None)),
            patch("app.routers.chat._persist_streamed_chat_turn", new=AsyncMock(return_value=None)),
        ):
            resp = await chat_send(
                ChatRequest(message="hello again", provider_name="xyleisure", model="gemini-4-neon-xhigh"),
                db=self.db,
                current_user=fresh_user,
                request=None,
            )
            raw = await _collect(resp)
        self.assertIn("data: [DONE]", raw)

        async with self.Session() as check_db:
            pref = await check_db.scalar(select(AIModelPreference).where(
                AIModelPreference.user_id == user_id,
                AIModelPreference.provider_name == "xyleisure",
                AIModelPreference.model == "gemini-4-neon-xhigh",
            ))
            self.assertIsNotNone(pref)
            self.assertEqual(pref.availability_status, "available")
            self.assertIsNone(pref.availability_reason)


class ModelAvailabilityMigrationTests(unittest.TestCase):
    def test_alembic_upgrade_and_downgrade_20261206_87(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "mig87.db"
            cfg = _alembic_config(f"sqlite+aiosqlite:///{db_path}")
            command.upgrade(cfg, "20261128_86")
            command.upgrade(cfg, "20261206_87")
            with sqlite3.connect(db_path) as conn:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(ai_model_preferences)")}
                self.assertTrue({"availability_status", "availability_reason", "availability_checked_at"} <= cols)
            command.downgrade(cfg, "20261128_86")
            with sqlite3.connect(db_path) as conn:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(ai_model_preferences)")}
                self.assertFalse({"availability_status", "availability_reason", "availability_checked_at"} & cols)
            command.upgrade(cfg, "head")


if __name__ == "__main__":
    unittest.main()
