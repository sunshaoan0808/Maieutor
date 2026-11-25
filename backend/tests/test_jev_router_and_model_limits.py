"""No-network tests for model-specific settings and safe JEV fallbacks."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.database import Base
import app.models  # noqa: F401
from app.models.user import User
from app.models.ai_settings import AIProviderSetting
from app.models.ai_model_preference import AIToolRouterSetting, AIModelPreference
from app.routers.ai_settings import (
    ModelLimitUpdate, ToolRouterUpdate, get_model_limits,
    update_model_limits, get_tool_router, update_tool_router,
)
from app.services.ai_tool_router import should_use_primary_tool_loop, parse_router_response


class ModelIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine('sqlite+aiosqlite:///:memory:')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.session_factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.db = self.session_factory()
        self.user = User(username='jev-route-test', email='jev-route@example.test', hashed_password='fixture')
        self.db.add(self.user)
        await self.db.commit()
        self.db.add(AIProviderSetting(user_id=self.user.id, provider_name='gateway',
                                      display_name='Gateway', api_protocol='chat_completions',
                                      api_key='encrypted_fixture', model='gpt-a',
                                      base_url='https://gateway.example/v1', enabled=True))
        await self.db.commit()

    async def asyncTearDown(self):
        await self.db.close()
        await self.engine.dispose()

    async def test_two_models_on_one_connection_have_separate_limits(self):
        a = await update_model_limits('gateway', ModelLimitUpdate(max_context_tokens=500000, max_output_tokens=128000),
                                      model='gpt-a', db=self.db, current_user=self.user)
        b = await update_model_limits('gateway', ModelLimitUpdate(max_context_tokens=64000, max_output_tokens=16000),
                                      model='gpt-b', db=self.db, current_user=self.user)
        self.assertEqual((a.max_context_tokens, a.max_output_tokens), (500000, 128000))
        self.assertEqual((b.max_context_tokens, b.max_output_tokens), (64000, 16000))
        reread = await get_model_limits('gateway', model='gpt-a', db=self.db, current_user=self.user)
        self.assertEqual(reread.max_context_tokens, 500000)
        from sqlalchemy import select
        prefs = (await self.db.scalars(select(AIModelPreference).where(
            AIModelPreference.user_id == self.user.id))).all()
        self.assertEqual(len(prefs), 2)

    async def test_factory_uses_exact_model_limits(self):
        from app.ai.factory import AIProviderFactory
        await update_model_limits('gateway', ModelLimitUpdate(max_context_tokens=500000, max_output_tokens=128000),
                                  model='gpt-a', db=self.db, current_user=self.user)
        await update_model_limits('gateway', ModelLimitUpdate(max_context_tokens=64000, max_output_tokens=16000),
                                  model='gpt-b', db=self.db, current_user=self.user)
        with patch('app.ai.factory.user_provider_key', return_value='fixture-user-key'), \
             patch('app.utils.outbound_url.validate_ai_provider_url', new=AsyncMock(return_value='https://gateway.example/v1')):
            first = await AIProviderFactory.create_provider(provider_name='gateway', model='gpt-a', db=self.db, user_id=self.user.id)
            second = await AIProviderFactory.create_provider(provider_name='gateway', model='gpt-b', db=self.db, user_id=self.user.id)
        self.assertEqual(first.model_profile.context_window, 500000)
        self.assertEqual(second.model_profile.context_window, 64000)
        self.assertEqual(second.model_profile.max_output, 16000)

    async def test_jev_disabled_by_default_and_requires_owned_connection(self):
        self.assertFalse((await get_tool_router(db=self.db, current_user=self.user)).enabled)
        with self.assertRaises(Exception):
            await update_tool_router(ToolRouterUpdate(enabled=True, provider_name='foreign', model='jev-latest'),
                                     db=self.db, current_user=self.user)
        with patch('app.routers.ai_settings.user_provider_key', return_value='user-owned-fixture-key'):
            value = await update_tool_router(ToolRouterUpdate(enabled=True, provider_name='gateway', model='jev-latest'),
                                             db=self.db, current_user=self.user)
        self.assertTrue(value.enabled)
        self.assertEqual(value.model, 'jev-latest')
        self.assertTrue((await get_tool_router(db=self.db, current_user=self.user)).enabled)
        self.assertFalse((await update_tool_router(ToolRouterUpdate(enabled=False, provider_name='gateway', model='jev-latest'),
                                                   db=self.db, current_user=self.user)).enabled)


class RouterFallbackTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_direct_result_requires_valid_json_and_high_confidence(self):
        self.assertTrue(parse_router_response('{"route":"tools"}'))
        self.assertFalse(parse_router_response('{"route":"direct","confidence":0.95}'))
        for invalid in ('not JSON', '{"route":"direct","confidence":0.4}',
                        '{"route":"direct","confidence":true}', '{}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_router_response(invalid)

    async def _run(self, responses, enabled=True):
        config = AIToolRouterSetting(user_id=8, enabled=enabled, provider_name='gateway', model='jev-latest')
        db = SimpleNamespace(scalar=AsyncMock(return_value=config))
        provider = SimpleNamespace(chat=AsyncMock(side_effect=responses))
        with patch('app.services.ai_tool_router.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)) as create:
            decision = await should_use_primary_tool_loop(db, user_id=8, user_message='请你解释这个复杂的技术概念，说明原理和实际使用场景', tool_names=['get_goals', 'search_notes'])
        return decision, provider.chat.call_count, create.call_count

    async def test_jev_classifies_only_and_retries_before_falling_back(self):
        choice, calls, created = await self._run(['{"route":"direct","confidence":0.99}'])
        self.assertFalse(choice)
        self.assertEqual((calls, created), (1, 1))
        choice, calls, _ = await self._run([TimeoutError(), ValueError('bad response'), '{"route":"tools"}'])
        self.assertTrue(choice)
        self.assertEqual(calls, 3)
        choice, calls, _ = await self._run([TimeoutError()] * 3)
        self.assertTrue(choice)
        self.assertEqual(calls, 3)

    async def test_off_does_not_call_the_jev_model(self):
        decision, calls, created = await self._run([], enabled=False)
        self.assertTrue(decision)
        self.assertEqual((calls, created), (0, 0))

if __name__ == "__main__":
    unittest.main()
