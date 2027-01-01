"""No-network regression tests for two-axis JEV/RAG/Tool Runtime routing."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.ai.turn_runtime import plan_runtime_route
from app.services.ai_tool_router import (
    RuntimeRouteDecision, parse_runtime_route_response,
    route_runtime_capabilities,
)


def response(tool='tools', retrieval='retrieve', tool_score=0.99, retrieval_score=0.99):
    import json
    return json.dumps({
        'tool_route': tool, 'retrieval_route': retrieval,
        'tool_confidence': tool_score, 'retrieval_confidence': retrieval_score,
    })


class RuntimeTwoAxisRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def route(self, answers, *, message='请解释 Python 的装饰器如何工作的原理和具体例子',
                    enabled=True, **kwargs):
        setting = SimpleNamespace(enabled=enabled, user_id=18, provider_name='jev', model='jev-latest')
        db = SimpleNamespace(scalar=AsyncMock(return_value=setting))
        fake = SimpleNamespace(chat=AsyncMock(side_effect=answers), max_output_tokens=2048)
        with patch('app.services.ai_tool_router.AIProviderFactory.create_provider',
                   new=AsyncMock(return_value=fake)) as factory:
            result = await plan_runtime_route(db, user_id=18, user_message=message,
                                              tool_names=['search_notes', 'search_materials', 'remember'],
                                              **kwargs)
        return result, fake, factory

    def test_independent_rag_and_tool_decisions(self):
        for payload, expected in [
            (response('direct', 'skip'), (False, False)),
            (response('tools', 'skip'), (True, False)),
            (response('direct', 'retrieve'), (False, True)),
            (response('tools', 'retrieve'), (True, True)),
        ]:
            with self.subTest(payload=payload):
                parsed = parse_runtime_route_response(payload)
                self.assertEqual((parsed.use_tools, parsed.auto_retrieve), expected)

    def test_invalid_and_low_confidence_do_not_suppress_capabilities(self):
        for payload in [
            response('direct', 'skip', tool_score=0.2),
            response('tools', 'skip', retrieval_score=0.2),
            '{"tool_route":"direct","retrieval_route":"skip","tool_confidence":true,"retrieval_confidence":1}',
            'invalid', '{"tool_route":"direct"}',
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                parse_runtime_route_response(payload)
        self.assertEqual(parse_runtime_route_response('{"route":"direct","confidence":0.95}'),
                         RuntimeRouteDecision(use_tools=False, auto_retrieve=True, source='jev'))

    async def test_one_call_plans_both_axes_without_executing_tools(self):
        result, provider, factory = await self.route([response('direct', 'skip')])
        self.assertEqual((result.use_tools, result.auto_retrieve, result.source, result.attempts),
                         (False, False, 'jev', 1))
        self.assertEqual(provider.chat.await_count, 1)
        self.assertEqual(factory.await_count, 1)
        self.assertEqual(provider.max_output_tokens, 256)
        sent = provider.chat.await_args.kwargs
        self.assertNotIn('api_key', repr(sent))
        self.assertIn('tool_route', sent['system_prompt'])
        self.assertIn('retrieval_route', sent['system_prompt'])

    async def test_failure_retry_twice_then_full_primary_fallback(self):
        result, provider, _ = await self.route([TimeoutError(), ValueError('invalid JSON'), TimeoutError()])
        self.assertEqual((result.use_tools, result.auto_retrieve, result.source, result.attempts),
                         (True, True, 'fallback', 3))
        self.assertEqual(provider.chat.await_count, 3)
        result, provider, _ = await self.route([TimeoutError(), ValueError('bad'), response('tools', 'retrieve')])
        self.assertEqual((result.use_tools, result.auto_retrieve, result.attempts), (True, True, 3))
        self.assertEqual(provider.chat.await_count, 3)

    async def test_explicit_materials_and_user_tool_requests_cannot_be_overruled(self):
        result, _, _ = await self.route([response('direct', 'skip')], has_explicit_materials=True)
        self.assertTrue(result.auto_retrieve)
        result, _, _ = await self.route([response('direct', 'skip')],
                                        message='帮我搜索我的笔记里有关 Agent 工具调用的知识点')
        self.assertTrue(result.use_tools)
        self.assertTrue(result.auto_retrieve)
        result, _, _ = await self.route([response('direct', 'skip')], has_image=True)
        self.assertTrue(result.auto_retrieve)
        self.assertTrue(result.use_tools)
        result, _, _ = await self.route([response('direct', 'skip')], has_selected_skill=True)
        self.assertTrue(result.use_tools)
        result, _, _ = await self.route([response('direct', 'skip')],
                                        message='请帮我制定一套考试学习计划并安排每日任务')
        self.assertTrue(result.use_tools)
        self.assertTrue(result.auto_retrieve)
        result, _, _ = await self.route([response('direct', 'skip')],
                                        message='这个问题和上一轮相关，你继续分析一下')
        self.assertTrue(result.use_tools)
        self.assertTrue(result.auto_retrieve)

    async def test_disabled_short_follow_up_and_resume_keep_full_runtime(self):
        result, fake, factory = await self.route([], enabled=False)
        self.assertTrue(result.auto_retrieve and result.use_tools)
        self.assertEqual(factory.await_count, 0)
        result, fake, factory = await self.route([], message='继续上次的任务')
        self.assertTrue(result.auto_retrieve and result.use_tools)
        self.assertEqual(factory.await_count, 0)
        result, fake, factory = await self.route([], resume=True)
        self.assertTrue(result.auto_retrieve and result.use_tools)
        self.assertEqual(factory.await_count, 0)

    async def test_direct_systemone_credentials_route_without_chat_provider(self):
        import httpx
        from app.utils.secret_crypto import encrypt_secret

        setting = SimpleNamespace(
            enabled=True,
            user_id=18,
            provider_name=None,
            base_url='https://openrouter.ai/api/v1',
            api_key=encrypt_secret('sk-or-direct-test'),
            model='jev-latest',
        )
        db = SimpleNamespace(scalar=AsyncMock(return_value=setting))
        captured = {}

        async def fake_post(url, *, headers=None, json=None):
            captured['url'] = url
            captured['headers'] = headers
            captured['json'] = json
            return httpx.Response(
                200,
                request=httpx.Request('POST', url),
                json={
                    'model': 'typesafe/jev-1.14',
                    'answers': {
                        'tool_route': {'type': 'choice', 'choice': 'direct', 'confidence': 0.97, 'probabilities': {'direct': 0.98, 'tools': 0.02}},
                        'retrieval_route': {'type': 'choice', 'choice': 'skip', 'confidence': 0.98, 'probabilities': {'skip': 0.99, 'retrieve': 0.01}},
                    },
                },
            )

        class FakeTransport:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            post = staticmethod(fake_post)

        with patch('app.services.ai_tool_router.validate_ai_provider_url', new=AsyncMock(return_value='https://openrouter.ai/api/v1')), \
             patch('app.services.ai_tool_router.create_ai_http_client', return_value=FakeTransport()), \
             patch('app.services.ai_tool_router.AIProviderFactory.create_provider', new=AsyncMock()) as factory:
            result = await plan_runtime_route(
                db,
                user_id=18,
                user_message='请解释 Python 装饰器的底层原理和常见使用场景',
                tool_names=['search_notes', 'search_materials'],
            )

        self.assertEqual((result.use_tools, result.auto_retrieve, result.source, result.attempts), (False, False, 'jev', 1))
        self.assertEqual(factory.await_count, 0)
        self.assertEqual(captured['url'], 'https://openrouter.ai/api/v1/systemone')
        self.assertEqual(captured['headers']['Authorization'], 'Bearer sk-or-direct-test')
        self.assertEqual(captured['json']['model'], 'jev-latest')
        self.assertIn('tool_route', captured['json']['questions'])
        self.assertIn('retrieval_route', captured['json']['questions'])

    async def test_explicit_material_titles_and_attached_ids_are_still_honored(self):
        from app.routers import chat
        from app.services import chat_prompt_assembly
        from app.services.context_builder import ContextBuilder
        with patch.object(chat_prompt_assembly, '_detect_materials_from_message', new=AsyncMock(return_value=[])) as detect, \
             patch.object(chat_prompt_assembly, '_build_system_prompt_with_rag', new=AsyncMock(return_value='prompt')) as rag, \
             patch('app.routers.prompt_templates.get_user_prompt', new=AsyncMock(return_value='')), \
             patch('app.services.profile_service.get_or_compute_profile', new=AsyncMock(side_effect=ValueError('offline'))), \
             patch('app.services.agent_service.build_agent_brief', new=AsyncMock(side_effect=ValueError('offline'))), \
             patch.object(chat_prompt_assembly, 'request_for_user', new=AsyncMock(side_effect=ValueError('offline'))):
            await chat._resolve_materials_and_build_prompt(
                message='解释 Python 装饰器与闭包的区别', manual_ids=[7],
                conversation_id=None, db=SimpleNamespace(), user_id=18,
                chat_mode='internal_plain', context_builder=ContextBuilder())
            detect.assert_awaited_once()
            self.assertEqual(rag.await_args.args[1], [7])


if __name__ == '__main__':
    unittest.main()
