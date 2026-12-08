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
    ModelLimitUpdate, ToolRouterTestRequest, ToolRouterUpdate, get_model_limits,
    list_providers, test_tool_router as run_test_tool_router, update_model_limits, get_tool_router, update_tool_router,
)
from app.services.ai_tool_router import (
    parse_router_response,
    parse_systemone_route_response,
    resolve_jev_endpoint,
    should_use_primary_tool_loop,
)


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
        providers = await list_providers(db=self.db, current_user=self.user)
        gateway = next(p for p in providers if p.provider_name == 'gateway')
        self.assertEqual(gateway.model_limits['gpt-a'].max_context_tokens, 500000)
        self.assertEqual(gateway.model_limits['gpt-a'].max_output_tokens, 128000)
        self.assertEqual(gateway.model_limits['gpt-b'].max_context_tokens, 64000)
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

    async def test_jev_direct_base_url_and_api_key_encrypted_and_origin_protected(self):
        from sqlalchemy import select
        from app.utils.secret_crypto import is_encrypted_secret

        with patch('app.routers.ai_settings.validate_ai_provider_url',
                   new=AsyncMock(side_effect=lambda url: url.rstrip('/'))):
            saved = await update_tool_router(
                ToolRouterUpdate(
                    enabled=True,
                    base_url='https://openrouter.ai/api/v1/',
                    api_key='sk-or-secret-987654',
                    model='jev-latest',
                ),
                db=self.db,
                current_user=self.user,
            )
            self.assertTrue(saved.enabled)
            self.assertEqual(saved.base_url, 'https://openrouter.ai/api/v1')
            self.assertTrue(saved.has_api_key)
            self.assertEqual(saved.api_key_masked, 'sk-****7654')
            self.assertIsNone(saved.provider_name)
            self.assertEqual(saved.protocol, 'systemone')

            row = await self.db.scalar(select(AIToolRouterSetting).where(AIToolRouterSetting.user_id == self.user.id))
            self.assertTrue(is_encrypted_secret(row.api_key))
            self.assertNotIn('sk-or-secret-987654', row.api_key)

            # Same origin without api_key reuses stored key
            resaved = await update_tool_router(
                ToolRouterUpdate(
                    enabled=True,
                    base_url='https://openrouter.ai/api/v1',
                    model='typesafe/jev-1.14',
                ),
                db=self.db,
                current_user=self.user,
            )
            self.assertTrue(resaved.has_api_key)
            self.assertEqual(resaved.model, 'typesafe/jev-1.14')

            # Different origin without api_key must be rejected
            with self.assertRaises(Exception):
                await update_tool_router(
                    ToolRouterUpdate(
                        enabled=True,
                        base_url='https://api.typesafe.ai/v1',
                        model='jev-latest',
                    ),
                    db=self.db,
                    current_user=self.user,
                )

            # Test endpoint also blocks reusing saved key on a changed origin
            blocked = await run_test_tool_router(
                ToolRouterTestRequest(base_url='https://api.typesafe.ai/v1', model='jev-latest'),
                db=self.db,
                current_user=self.user,
            )
            self.assertFalse(blocked.success)
            self.assertIn('API Key', blocked.message)

            # Test endpoint succeeds on same origin using saved key
            with patch('app.services.ai_tool_router.test_jev_connection',
                       new=AsyncMock(return_value=(True, 'JEV 连接测试通过（typesafe/jev-1.14）', 'typesafe/jev-1.14'))) as probe:
                tested = await run_test_tool_router(
                    ToolRouterTestRequest(base_url='https://openrouter.ai/api/v1', model='jev-latest'),
                    db=self.db,
                    current_user=self.user,
                )
            self.assertTrue(tested.success)
            self.assertEqual(probe.await_args.kwargs['api_key'], 'sk-or-secret-987654')

    async def test_http_put_tool_router_is_not_shadowed_by_provider_name_route(self):
        import httpx
        from fastapi import FastAPI
        from app.auth import get_current_user
        from app.database import get_db
        from app.routers.ai_settings import router as ai_settings_router

        app = FastAPI()
        app.include_router(ai_settings_router, prefix='/api/ai/settings')

        async def _override_db():
            yield self.db

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_current_user] = lambda: self.user

        with patch('app.routers.ai_settings.validate_ai_provider_url',
                   new=AsyncMock(side_effect=lambda url: url.rstrip('/'))):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url='http://testserver',
            ) as client:
                put_res = await client.put('/api/ai/settings/tool-router', json={
                    'enabled': True,
                    'base_url': 'https://api.typesafe.ai/v1',
                    'api_key': 'ts-http-test-9999',
                    'model': 'jev-latest',
                })
                self.assertEqual(put_res.status_code, 200, put_res.text)
                body = put_res.json()
                self.assertTrue(body['enabled'])
                self.assertEqual(body['base_url'], 'https://api.typesafe.ai/v1')
                self.assertTrue(body['has_api_key'])
                self.assertEqual(body['api_key_masked'], 'ts-****9999')

                get_res = await client.get('/api/ai/settings/tool-router')
                self.assertEqual(get_res.status_code, 200)
                self.assertTrue(get_res.json()['enabled'])

    def test_resolve_jev_endpoint_handles_official_and_openrouter_urls(self):
        self.assertEqual(resolve_jev_endpoint('https://api.typesafe.ai/v1'), 'https://api.typesafe.ai/v1/systemone')
        self.assertEqual(resolve_jev_endpoint('https://api.typesafe.ai'), 'https://api.typesafe.ai/v1/systemone')
        self.assertEqual(resolve_jev_endpoint('https://openrouter.ai/api/v1'), 'https://openrouter.ai/api/v1/systemone')
        self.assertEqual(resolve_jev_endpoint('https://openrouter.ai/api'), 'https://openrouter.ai/api/v1/systemone')
        self.assertEqual(resolve_jev_endpoint('https://openrouter.ai/api/v1/systemone'), 'https://openrouter.ai/api/v1/systemone')
        self.assertEqual(resolve_jev_endpoint('https://openrouter.ai/api/alpha/decisions'), 'https://openrouter.ai/api/alpha/decisions')

    def test_parse_systemone_typed_choice_answers(self):
        decision = parse_systemone_route_response({
            'model': 'typesafe/jev-1.14',
            'answers': {
                'tool_route': {'type': 'choice', 'choice': 'direct', 'confidence': 0.96, 'probabilities': {'direct': 0.97, 'tools': 0.03}},
                'retrieval_route': {'type': 'choice', 'choice': 'skip', 'confidence': 0.98, 'probabilities': {'skip': 0.99, 'retrieve': 0.01}},
            },
        })
        self.assertFalse(decision.use_tools)
        self.assertFalse(decision.auto_retrieve)
        with self.assertRaises(ValueError):
            parse_systemone_route_response({
                'answers': {
                    'tool_route': {'type': 'choice', 'choice': 'direct', 'confidence': 0.65, 'probabilities': {'direct': 0.65, 'tools': 0.35}},
                    'retrieval_route': {'type': 'choice', 'choice': 'skip', 'confidence': 0.99, 'probabilities': {'skip': 0.99, 'retrieve': 0.01}},
                },
            })


class RouterFallbackTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_direct_result_requires_valid_json_and_high_confidence(self):
        self.assertTrue(parse_router_response('{"route":"tools"}'))
        self.assertFalse(parse_router_response('{"route":"direct","confidence":0.95}'))
        for invalid in ('not JSON', '{"route":"direct","confidence":0.4}',
                        '{"route":"direct","confidence":true}', '{}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_router_response(invalid)

    async def _run(self, responses, enabled=True, message='请解释关系型数据库事务隔离级别，说明原理和实际使用场景'):
        config = AIToolRouterSetting(user_id=8, enabled=enabled, provider_name='gateway', model='jev-latest')
        db = SimpleNamespace(scalar=AsyncMock(return_value=config))
        provider = SimpleNamespace(chat=AsyncMock(side_effect=responses))
        with patch('app.services.ai_tool_router.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)) as create:
            decision = await should_use_primary_tool_loop(db, user_id=8, user_message=message, tool_names=['get_goals', 'search_notes'])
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

    async def test_ambiguous_follow_up_keeps_tools_despite_direct_classifier(self):
        decision, calls, created = await self._run(
            ['{"route":"direct","confidence":0.99}'],
            message='请你解释这个复杂的技术概念，说明原理和实际使用场景',
        )
        self.assertTrue(decision)
        self.assertEqual((calls, created), (1, 1))

if __name__ == "__main__":
    unittest.main()
