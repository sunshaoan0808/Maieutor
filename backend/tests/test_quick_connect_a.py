import unittest
import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from app.database import Base
import app.models
from app.models.user import User
from app.models.ai_settings import AIProviderSetting
from app.models.ai_routing import AIRoutingSetting
from app.routers.ai_settings import (
    ProviderCreate, ProviderUpdate, QuickConnectRequest, create_provider, quick_connect_provider, update_provider,
)
from app.ai.quick_connect import detect_candidate, choose_chat_model
from app.utils.provider_credentials import user_provider_key


class QuickConnectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine=create_async_engine('sqlite+aiosqlite:///:memory:')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions=async_sessionmaker(self.engine, expire_on_commit=False)
        self.db=self.sessions()
        self.user=User(username='quick-setup', email='quick@example.test',hashed_password='not-used')
        self.db.add(self.user)
        await self.db.commit()
        self.db.add(AIRoutingSetting(user_id=self.user.id, scenario='chat_main',provider_name=None,model=None))
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()
        await self.engine.dispose()

    async def test_save_only_after_success_and_never_echo_key(self):
        key='sk-ant-this-is-only-a-test-key'
        fake=SimpleNamespace(chat=AsyncMock(return_value='ok'))
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://api.anthropic.com')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(return_value=['claude-sonnet-5-5','embeddings-only'])), \
             patch('app.ai.factory.AIProviderFactory.create_provider_from_settings', return_value=fake):
            result=await quick_connect_provider(QuickConnectRequest(api_key=key), self.db, self.user)
        assert result.model == 'claude-sonnet-5-5'
        assert result.api_protocol == 'messages'
        assert key not in result.model_dump_json()
        provider=(await self.db.scalars(select(AIProviderSetting).where(AIProviderSetting.provider_name==result.provider_name))).one()
        assert provider.is_active and provider.credential_source == 'user'
        assert key not in provider.api_key
        assert user_provider_key(provider) == key
        route=(await self.db.scalars(select(AIRoutingSetting).where(AIRoutingSetting.scenario=='chat_main'))).one()
        assert route.provider_name is None and route.model is None

    async def test_primary_save_switches_accounts_default_and_preserves_scene_overrides(self):
        from app.ai.factory import AIProviderFactory
        current = await create_provider(ProviderCreate(
            display_name="original", model="model-a", api_key="test-one", make_active=True,
            max_context_tokens=32000,
        ), self.db, self.user)
        route = (await self.db.scalars(select(AIRoutingSetting))).one()
        route.provider_name, route.model = current.provider_name, "model-a"
        other_user = User(username="other", email="other@example.test", hashed_password="unused")
        self.db.add(other_user)
        await self.db.commit()
        other = await create_provider(ProviderCreate(
            display_name="original", model="other-model", api_key="test-other", make_active=True,
        ), self.db, other_user)
        second = await create_provider(ProviderCreate(
            display_name="alternate", model="model-b", api_key="test-two", make_active=True,
        ), self.db, self.user)
        saved = await update_provider(second.provider_name, ProviderUpdate(
            model="model-c", available_models=["model-b", "model-c"],
        ), self.db, self.user)
        assert saved.is_active and saved.available_models == ["model-b", "model-c"]
        following = await AIProviderFactory.create_provider(db=self.db, user_id=self.user.id, scenario="wrong_detect")
        pinned = await AIProviderFactory.create_provider(db=self.db, user_id=self.user.id, scenario="chat_main")
        assert (following.provider_name, following.model) == (second.provider_name, "model-c")
        assert (pinned.provider_name, pinned.model) == (current.provider_name, "model-a")
        saved = await update_provider(current.provider_name, ProviderUpdate(make_active=True), self.db, self.user)
        assert saved.is_active and saved.max_context_tokens == 32000
        active = (await self.db.scalars(select(AIProviderSetting).where(AIProviderSetting.is_active.is_(True)))).all()
        assert {(row.user_id, row.provider_name) for row in active} == {
            (self.user.id, current.provider_name), (other_user.id, other.provider_name),
        }

    async def test_switching_model_clears_stale_scenario_route(self):
        from app.ai.factory import AIProviderFactory
        current = await create_provider(ProviderCreate(
            display_name="primary", model="old-model", api_key="test-key", make_active=True,
            available_models=["old-model"],
        ), self.db, self.user)
        route = (await self.db.scalars(select(AIRoutingSetting).where(
            AIRoutingSetting.scenario == 'chat_main'))).one()
        route.provider_name, route.model = current.provider_name, "removed-model"
        await self.db.commit()
        await update_provider(current.provider_name, ProviderUpdate(
            model="new-model", available_models=["new-model"],
        ), self.db, self.user)
        await self.db.refresh(route)
        assert route.provider_name == current.provider_name
        assert route.model is None
        provider = await AIProviderFactory.create_provider(
            db=self.db, user_id=self.user.id, scenario="chat_main")
        assert (provider.provider_name, provider.model) == (current.provider_name, "new-model")

    async def test_failed_probe_never_saves_provider_or_key(self):
        fake=SimpleNamespace(chat=AsyncMock(side_effect=RuntimeError('upstream failed')))
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://api.anthropic.com')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(return_value=['claude-sonnet-5-5'])), \
             patch('app.ai.factory.AIProviderFactory.create_provider_from_settings', return_value=fake):
            with self.assertRaises(Exception) as context:
                await quick_connect_provider(QuickConnectRequest(api_key='sk-ant-invalid'), self.db, self.user)
            assert context.exception.status_code == 400
        assert (await self.db.scalars(select(AIProviderSetting))).all() == []

    async def test_unknown_key_not_sent_to_any_remote_provider(self):
        assert detect_candidate('sk-a-totally-unknown-provider') is None
        assert choose_chat_model(['embedding-3', 'whisper', 'deepseek-chat']) == 'deepseek-chat'
        with patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock()) as fetch:
            with self.assertRaises(Exception) as context:
                await quick_connect_provider(QuickConnectRequest(api_key='sk-unknown'), self.db, self.user)
            assert context.exception.status_code == 400
            fetch.assert_not_awaited()

    async def test_custom_endpoint_404_models_requests_model_id_and_succeeds_with_manual_model(self):
        not_found = RuntimeError('404 Not Found: /v1/models')
        not_found.status_code = 404
        # Without manual model ID -> returns model_required so UI expands Model ID input
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://relay.example.com/v1')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(side_effect=not_found)):
            with self.assertRaises(Exception) as context:
                await quick_connect_provider(
                    QuickConnectRequest(api_key='sk-custom-relay-123456', base_url='https://relay.example.com/v1'),
                    self.db,
                    self.user,
                )
            assert context.exception.status_code == 400
            assert context.exception.detail['code'] == 'model_required'

        # With manual model ID -> falls back to direct chat verification and succeeds!
        fake = SimpleNamespace(chat=AsyncMock(return_value='ok'))
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://relay.example.com/v1')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(side_effect=not_found)), \
             patch('app.ai.factory.AIProviderFactory.create_provider_from_settings', return_value=fake):
            result = await quick_connect_provider(
                QuickConnectRequest(
                    api_key='sk-custom-relay-123456',
                    base_url='https://relay.example.com/v1',
                    model='my-private-chat',
                ),
                self.db,
                self.user,
            )
            assert result.connected is True
            assert result.model == 'my-private-chat'

    async def test_auth_failure_does_not_ask_user_to_guess_model_id(self):
        unauth = RuntimeError('401 Unauthorized: invalid_api_key')
        unauth.status_code = 401
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://relay.example.com/v1')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(side_effect=unauth)):
            with self.assertRaises(Exception) as context:
                await quick_connect_provider(
                    QuickConnectRequest(
                        api_key='sk-bad-auth-123456',
                        base_url='https://relay.example.com/v1',
                        model='my-private-chat',
                    ),
                    self.db,
                    self.user,
                )
            assert context.exception.status_code == 400
            assert context.exception.detail['code'] == 'connection_failed'


@pytest.mark.asyncio
async def test_unknown_key_prefix_cannot_trigger_remote_discovery():
    from app.ai.quick_connect import detect_candidate
    assert detect_candidate('sk-some-other-vendor') is None
    assert detect_candidate('sk-some-other-vendor', provider_hint='deepseek').name == 'deepseek'


class QuickConnectOrderingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.db = self.sessions()
        self.user = User(username='qc-order', email='qc-order@example.test', hashed_password='not-used')
        self.db.add(self.user)
        await self.db.commit()
        await self.db.refresh(self.user)

    async def asyncTearDown(self):
        await self.db.close()
        await self.engine.dispose()

    async def test_stale_out_of_order_attempt_cannot_overwrite_newer_model_or_create_duplicate(self):
        from fastapi import HTTPException
        fake = SimpleNamespace(chat=AsyncMock(return_value='ok'))
        sid = 'session-order-test-1'
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://relay.example.com/v1')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(return_value=(['model-old', 'model-new'], {}))), \
             patch('app.ai.factory.AIProviderFactory.create_provider_from_settings', return_value=fake):
            # Newer attempt 2 completes first
            r2 = await quick_connect_provider(
                QuickConnectRequest(
                    api_key='sk-custom-relay-123456',
                    base_url='https://relay.example.com/v1',
                    model='model-new',
                    client_session_id=sid,
                    attempt=2,
                ),
                self.db,
                self.user,
            )
            assert r2.model == 'model-new'

            # Slower older attempt 1 arrives late -> must be rejected with 409 without touching DB!
            with self.assertRaises(HTTPException) as ctx:
                await quick_connect_provider(
                    QuickConnectRequest(
                        api_key='sk-custom-relay-123456',
                        base_url='https://relay.example.com/v1',
                        model='model-old',
                        client_session_id=sid,
                        attempt=1,
                    ),
                    self.db,
                    self.user,
                )
            assert ctx.exception.status_code == 409

            # Attempt 3 in same panel updates existing row in-place rather than creating custom-2
            r3 = await quick_connect_provider(
                QuickConnectRequest(
                    api_key='sk-custom-relay-123456',
                    base_url='https://relay.example.com/v1',
                    model='model-new',
                    client_session_id=sid,
                    attempt=3,
                ),
                self.db,
                self.user,
            )
            assert r3.provider_name == r2.provider_name

        rows = (await self.db.scalars(select(AIProviderSetting).where(AIProviderSetting.user_id == self.user.id))).all()
        assert len(rows) == 1
        assert rows[0].model == 'model-new'
        assert rows[0].is_active is True

    async def test_disconnected_client_does_not_persist_provider(self):
        from fastapi import HTTPException
        fake = SimpleNamespace(chat=AsyncMock(return_value='ok'))
        req = SimpleNamespace(is_disconnected=AsyncMock(return_value=True))
        with patch('app.routers.ai_settings.validate_ai_provider_url', new=AsyncMock(return_value='https://relay.example.com/v1')), \
             patch('app.routers.ai_settings._fetch_model_catalog', new=AsyncMock(return_value=(['model-old'], {}))), \
             patch('app.ai.factory.AIProviderFactory.create_provider_from_settings', return_value=fake):
            with self.assertRaises(HTTPException) as ctx:
                await quick_connect_provider(
                    QuickConnectRequest(
                        api_key='sk-custom-relay-123456',
                        base_url='https://relay.example.com/v1',
                        model='model-old',
                    ),
                    self.db,
                    self.user,
                    req,
                )
            assert ctx.exception.status_code == 499
        rows = (await self.db.scalars(select(AIProviderSetting).where(AIProviderSetting.user_id == self.user.id))).all()
        assert rows == []
