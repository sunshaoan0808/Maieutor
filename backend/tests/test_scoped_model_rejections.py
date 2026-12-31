"""No network: real factory/SQLite, scripted upstream rejections and a frozen clock."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import runpy

import httpx
import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai import model_capability_store as store, tool_compat as compat
from app.ai.capability_errors import rejected_capability
from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.factory import AIProviderFactory
from app.ai.model_profile import resolve_profile
from app.ai.protocols import CHAT_COMPLETIONS, MESSAGES, RESPONSES
from app.ai.request_params import (
    _learn_and_adjust, build_compatible_request, request_parameters, stream_with_parameter_retry,
)
from app.models.ai_budget import AIBudgetSetting, AIUsageMonthly
from app.models.ai_model_capability import AIModelCapability, AIModelCapabilityRejection
from app.models.ai_model_preference import AIModelPreference
from app.models.ai_settings import AIProviderSetting
from app.models.user import User
from app.routers.ai_settings import (
    ProviderUpdate, clear_model_capability_cache, test_provider as probe, update_provider,
)
from app.services.chat_tool_dispatch import resolve_turn_tool_capabilities


URL = 'https://relay.invalid/v1'
MODEL = 'model-A'


def rejected(detail, status=400):
    request = httpx.Request('POST', URL)
    response = httpx.Response(status, request=request, json=detail)
    return httpx.HTTPStatusError('bad request', request=request, response=response)


@pytest.mark.parametrize('detail, expected', [
    ({'error': {'message': 'This model does not support function calling.'}}, 'tools'),
    ({'detail': '该模型暂不支持工具调用。'}, 'tools'),
    ({'error': {'code': 'unsupported_parameter', 'param': 'tools'}}, 'tools'),
    ({'error': {'code': 'tool_calling_not_supported'}}, 'tools'),
    ({'detail': [{'type': 'extra_forbidden', 'loc': ['body', 'tools']}]}, 'tools'),
    ({'error': {'message': '不支持的参数：tool_choice，请使用 tools 的默认行为'}}, 'tool_choice'),
    ({'error': {'message': '该模型的并行工具调用不受支持'}}, 'parallel_tool_calls'),
    ({'error': {'message': 'Unrecognized request argument supplied: tool_choice'}}, 'tool_choice'),
    ({'error': {'message': 'tools provided but parallel_tool_calls is not supported'}}, 'parallel_tool_calls'),
    ({'error': {'type': 'unsupported_parameter', 'param': 'temperature', 'message': 'tools present'}}, 'temperature'),
    ({'error': {'details': [{'fieldViolations': [
        {'field': 'generationConfig.thinkingConfig', 'description': 'Not supported'}]}]}}, 'thinking_config'),
    ({'detail': [{'loc': ['body', 'temperature'], 'type': 'value_error.extra'}]}, 'temperature'),
    ({'error': {'code': 'unsupported_value', 'param': 'tools', 'message': 'unsupported tools'}}, None),
    ({'detail': [{'loc': ['body', 'tools', 0, 'function'], 'type': 'extra_forbidden'}]}, None),
    ({'error': {'message': 'tools[0].function.parameters: unsupported schema'}}, None),
    ({'error': {'message': 'unsupported tools when temperature=0'}}, None),
    ({'error': {'message': 'Tools are not supported with streaming'}}, None),
    ({'error': {'code': 'unsupported_parameter', 'param': 'tools', 'message': 'unsupported tool_choice'}}, None),
    ({'error': {'message': 'unsupported value for tool_choice: required'}}, None),
    ({'error': {'message': '工具调用参数格式不支持'}}, None),
    ({'error': {'message': 'tools: invalid parameter'}}, None),
    ({'error': {'message': 'unknown error', 'input': 'unsupported tools'}}, None),
    ({'error': {'code': 'insufficient_quota', 'message': 'unsupported tools'}}, None),
])
def test_rejection_requires_an_explicit_top_level_feature(detail, expected):
    for status in (400, 422):
        exc = rejected(detail, status)
        assert rejected_capability(exc) == expected
        assert compat.is_tool_unsupported_error(exc) is (expected == 'tools')


@pytest.mark.parametrize('status', [401, 403, 404, 408, 429, 500, 502, 503, 504])
def test_http_status_wins_over_message_and_nested_error_code(status):
    for field in ('tools', 'temperature'):
        exc = rejected({'error': {'code': 400, 'message': f'unsupported parameter: {field}'}}, status)
        assert rejected_capability(exc) is None
        assert _learn_and_adjust(exc, CHAT_COMPLETIONS, MODEL, URL, {field: True}) is None


def test_sdk_structured_body_and_missing_status():
    exc = RuntimeError('unsupported tools')
    assert rejected_capability(exc) is None
    exc.status_code = 422
    exc.body = {'error': {'code': 'unsupported_parameter', 'param': 'tool_choice'}}
    assert rejected_capability(exc) == 'tool_choice'
    assert _learn_and_adjust(exc, CHAT_COMPLETIONS, MODEL, URL, {'tools': []}) is None


@pytest.mark.parametrize('codec', [ChatCompletionsCodec(), MessagesCodec(), ResponsesCodec()])
def test_tool_choice_retry_does_not_drop_declarations_or_lift_control(codec):
    scope = compat.CapabilityScope.temporary()
    kwargs = dict(model=MODEL, profile=resolve_profile(URL, MODEL), messages=[],
                  tools=[{'name': 'lookup'}], base_url=scope)
    body = build_compatible_request(codec, **kwargs)
    exc = rejected({'error': {'param': 'tool_choice', 'code': 'unsupported_parameter'}}, 422)
    retry = _learn_and_adjust(exc, codec.protocol, MODEL, scope, body)
    assert retry == build_compatible_request(codec, **kwargs)
    assert 'tool_choice' not in retry and retry['tools'] == body['tools']
    assert compat.tool_available(codec.protocol, scope, MODEL)
    for mode in ('none', 'required'):
        forced = build_compatible_request(codec, **kwargs, tool_choice=mode)
        assert 'tool_choice' in forced
        assert _learn_and_adjust(exc, codec.protocol, MODEL, scope, forced) is None


@pytest_asyncio.fixture
async def sessions(tmp_path, monkeypatch):
    engine = create_async_engine(f'sqlite+aiosqlite:///{tmp_path}/observations.db')
    async with engine.begin() as connection:
        for cls in (User, AIProviderSetting, AIBudgetSetting, AIUsageMonthly, AIModelPreference, AIModelCapability, AIModelCapabilityRejection):
            await connection.run_sync(cls.__table__.create)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr('app.database.async_session_maker', maker)
    monkeypatch.setattr('app.ai.factory.user_provider_key', lambda row: 'fixture')
    monkeypatch.setattr('app.utils.outbound_url.validate_ai_provider_url', AsyncMock(return_value=URL))
    async with maker.begin() as db:
        for uid in (1, 2):
            db.add(User(id=uid, username=f'fixture{uid}', email=f'{uid}@example.invalid', hashed_password='unused'))
        for pid, uid, name in ((1, 1, 'relay'), (2, 1, 'second'), (3, 2, 'relay')):
            db.add(AIProviderSetting(id=pid, user_id=uid, provider_name=name, display_name=name,
                                     base_url=URL, model=MODEL, api_protocol=CHAT_COMPLETIONS))
    try:
        yield maker
    finally:
        await engine.dispose()
        for uid, pid in ((1, 1), (1, 2), (2, 3)):
            compat.clear_cached_rejections(compat.CapabilityScope.saved(uid, pid, URL))


async def create(sessions, uid=1, name='relay', model=MODEL):
    async with sessions() as db:
        return await AIProviderFactory.create_provider(db=db, user_id=uid, provider_name=name, model=model)


def params(provider):
    return request_parameters(provider.api_protocol, provider.model, .3, 1000,
                              base_url=compat.capability_scope(provider))


def supports(provider):
    return resolve_turn_tool_capabilities(
        provider=provider, selected_skill=None, search_settings=None, request_web_search_enabled=False,
        resume_source_turn_id=None, resume_context_prompt=None, system_prompt='',
    ).supports_tools


@pytest.mark.asyncio
async def test_factory_restores_exact_owner_connection_wire_model_without_legacy_negatives(sessions):
    async with sessions.begin() as db:
        await store.persist_observations(db, URL, MODEL, {'supports_tools': False, 'context_window': 88000})
        await store.remember_unsupported_parameter(db, URL, MODEL, 'temperature')
    provider = await create(sessions)
    assert supports(provider) and provider.model_profile.supports_tools is not False
    assert provider.model_profile.context_window == 88000
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'), finish_reason='stop')],
                               usage=None)
    send = AsyncMock(side_effect=[rejected({'detail': '该模型不支持 temperature 参数'}, 422), response])
    provider.client.chat.completions.create = send
    assert await provider.chat([{'role': 'user', 'content': 'hi'}]) == 'ok'
    assert ['temperature' in c.kwargs for c in send.await_args_list] == [True, False]
    assert supports(provider)
    await compat.remember_provider_tool_unsupported(provider, rejected({'detail': '该模型不支持函数调用'}))
    assert not supports(provider)
    scope = provider.capability_scope
    await provider.aclose()
    compat.clear_cached_rejections(scope)  # process restart
    for kwargs in ({'uid': 2}, {'name': 'second'}, {'model': 'model-a'}):
        other = await create(sessions, **kwargs)
        assert supports(other) and 'temperature' in params(other)
        await other.aclose()
    async with sessions.begin() as db:
        assert not await store.restore_rejections(db, scope, RESPONSES, MODEL)
        assert not await store.restore_rejections(db, compat.CapabilityScope.saved(1, 1, URL + '/other'),
                                                  CHAT_COMPLETIONS, MODEL)
        rows = (await db.scalars(select(AIModelCapabilityRejection))).all()
        assert {row.capability for row in rows} == {'tools', 'temperature'}
        assert all('relay' not in row.base_url_hash for row in rows)
    same = await create(sessions)
    assert not supports(same) and 'temperature' not in params(same)
    assert same.model_profile.supports_tools is False
    await same.aclose()


@pytest.mark.asyncio
async def test_expiry_retest_and_manual_reset_are_per_capability(sessions, monkeypatch):
    now = datetime(2026, 12, 13, 9)
    monkeypatch.setattr(compat, 'utc_now_db', lambda: now)
    monkeypatch.setattr(store, 'utc_now_db', lambda: now)
    provider = await create(sessions)
    scope = provider.capability_scope
    await compat.remember_provider_tool_unsupported(provider, rejected({'detail': 'tools are not supported'}))
    now += timedelta(hours=2)
    await provider.observe_request_error(rejected({'detail': 'Unsupported parameter: temperature'}), params(provider))
    assert not supports(provider) and 'temperature' not in params(provider)
    async with sessions.begin() as db:
        assert await store.restore_rejections(db, scope, CHAT_COMPLETIONS, MODEL) == {'temperature', 'tools'}
    now += compat.REJECTION_TTL - timedelta(hours=2)
    assert supports(provider) and 'temperature' not in params(provider)
    async with sessions.begin() as db:
        assert await store.restore_rejections(db, scope, CHAT_COMPLETIONS, MODEL) == {'temperature'}
    # A renewed rejection updates the existing row without resetting other expiries.
    await compat.remember_provider_tool_unsupported(provider, rejected({'detail': 'tools are not supported'}))
    now += timedelta(hours=2)
    assert not supports(provider) and 'temperature' in params(provider)
    await provider.observe_request_error(rejected({'detail': 'Unsupported parameter: temperature'}), params(provider))
    async with sessions() as db:
        owner = SimpleNamespace(id=1)
        with pytest.raises(HTTPException) as exc:
            await clear_model_capability_cache('second', MODEL, db=db, current_user=SimpleNamespace(id=2))
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException) as exc:
            await clear_model_capability_cache('relay', MODEL, 'other', db, owner)
        assert exc.value.status_code == 422
        await clear_model_capability_cache('relay', MODEL, 'tools', db, owner)
        assert supports(provider) and 'temperature' not in params(provider)
        assert await store.restore_rejections(db, scope, CHAT_COMPLETIONS, MODEL) == {'temperature'}
        await clear_model_capability_cache('relay', MODEL, db=db, current_user=owner)
        assert 'temperature' in params(provider)
    fresh = await create(sessions)
    assert supports(fresh) and 'temperature' in params(fresh)
    await fresh.aclose()
    await provider.aclose()


@pytest.mark.asyncio
async def test_connection_probe_never_confuses_a_partial_rejection_or_5xx_with_model_failure(sessions, monkeypatch):
    monkeypatch.setattr('app.routers.ai_settings.user_provider_key', lambda row: 'fixture')
    monkeypatch.setattr('app.routers.ai_settings.validate_ai_provider_url', AsyncMock(return_value=URL))
    provider = SimpleNamespace(chat=AsyncMock(side_effect=[
        rejected({'error': {'param': 'temperature', 'code': 'unsupported_parameter'}}, 422),
        rejected({'error': {'message': 'model not found'}}, 500),
    ]))
    monkeypatch.setattr(AIProviderFactory, 'create_provider_from_settings', lambda **kwargs: provider)
    async with sessions() as db:
        for _ in range(2):
            result = await probe('relay', db=db, current_user=SimpleNamespace(id=1))
            assert not result.success
        assert not (await db.scalars(select(AIModelPreference))).all()


@pytest.mark.asyncio
async def test_changing_saved_connection_clears_only_its_observations(sessions):
    first = await create(sessions)
    other = await create(sessions, uid=2)
    for provider in (first, other):
        await compat.remember_provider_tool_unsupported(provider, rejected({'detail': 'unsupported tools'}))
        await provider.observe_request_error(rejected({'detail': 'unsupported temperature'}), params(provider))
    async with sessions() as db:
        await update_provider('relay', ProviderUpdate(api_protocol=RESPONSES), db=db, current_user=SimpleNamespace(id=1))
        assert supports(first) and 'temperature' in params(first)
        assert not supports(other) and 'temperature' not in params(other)
        assert not await store.restore_rejections(db, first.capability_scope, CHAT_COMPLETIONS, MODEL)
        assert await store.restore_rejections(db, other.capability_scope, CHAT_COMPLETIONS, MODEL) == {'tools', 'temperature'}
    await first.aclose()
    await other.aclose()


@pytest.mark.asyncio
async def test_transient_or_late_errors_do_not_seed_either_cache(sessions):
    provider = await create(sessions)
    await compat.remember_provider_tool_unsupported(provider, rejected({'detail': 'unsupported tools'}, 500))
    await provider.observe_request_error(rejected({'detail': 'unsupported temperature'}, 503), params(provider))

    async def late(params):
        yield 'sent'
        raise rejected({'detail': 'unsupported temperature'})

    with pytest.raises(httpx.HTTPStatusError):
        _ = [chunk async for chunk in stream_with_parameter_retry(
            CHAT_COMPLETIONS, MODEL, URL, .3, 1000, late, on_error=provider.observe_request_error)]
    assert supports(provider) and 'temperature' in params(provider)
    async with sessions() as db:
        assert not (await db.scalars(select(AIModelCapabilityRejection))).all()
    await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize('protocol', [CHAT_COMPLETIONS, MESSAGES, RESPONSES])
async def test_auto_search_controls_and_tool_fallback_are_connection_scoped(sessions, protocol):
    async with sessions.begin() as db:
        for pid in (1, 2):
            (await db.get(AIProviderSetting, pid)).api_protocol = protocol
    first = await create(sessions)
    other = await create(sessions, name='second')
    calls = []
    failures = {1: (422, 'tool_choice'), 3: (500, 'tools'), 4: (400, 'tools')}

    def capture(body):
        calls.append(body)
        if problem := failures.get(len(calls)):
            status, name = problem
            raise rejected({'error': {'param': name, 'code': 'unsupported_parameter'}}, status)

    async def chat_create(**body):
        capture(body)

        async def chunks():
            yield {'choices': [{'delta': {'content': 'ok'}, 'finish_reason': 'stop'}]}
        return chunks()

    class ResponsesStream:
        async def close(self):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type='response.output_text.delta', delta='ok')

    async def responses_create(**body):
        capture(body)
        return ResponsesStream()

    def messages_post(request):
        capture(json.loads(request.content))
        return httpx.Response(200, text='data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"ok"}}\n\n')

    for p in (first, other):
        if protocol == CHAT_COMPLETIONS:
            p.client.chat.completions.create = chat_create
        elif protocol == RESPONSES:
            p.client.responses.create = responses_create
        else:
            p._http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(messages_post))

    async def ask(provider):
        return [chunk async for chunk in provider.chat_stream_auto_web_search([{'role': 'user', 'content': 'hi'}])]

    assert await ask(first) == ['ok']
    assert 'tool_choice' in calls[0] and 'tool_choice' not in calls[1] and calls[1]['tools']
    with pytest.raises(httpx.HTTPStatusError):
        await ask(first)
    assert supports(first) and 'tool_choice' not in calls[2]
    assert (await ask(first))[-1] == 'ok'
    assert 'tools' in calls[3] and 'tools' not in calls[4]
    assert not supports(first) and supports(other)
    assert await ask(first) == ['ok'] and 'tools' not in calls[5]
    assert await ask(other) == ['ok'] and calls[6]['tools'] and 'tool_choice' in calls[6]
    async with sessions() as db:
        assert await store.restore_rejections(db, first.capability_scope, protocol, MODEL) == {'tool_choice', 'tools'}
    await first.aclose()
    await other.aclose()


@pytest.mark.asyncio
async def test_responses_inner_retry_does_not_write_to_shared_sdk_url():
    providers = [AIProviderFactory.create_provider_from_settings(
        'relay', 'fixture', MODEL, URL, RESPONSES) for _ in range(2)]
    one, two = providers

    def body(provider):
        return build_compatible_request(provider.codec, model=MODEL, profile=provider.model_profile,
                                        messages=[], tools=[], base_url=provider.capability_scope)

    async def stream():
        yield {'type': 'response.output_text.delta', 'delta': 'ok'}

    one.client.responses.create = AsyncMock(side_effect=[rejected({'detail': '不支持参数 include'}), stream()])
    assert [e.data['text'] async for e in one.codec.stream(one.client, body(one))] == ['ok']
    assert 'include' not in body(one) and 'include' in body(two)
    assert 'include' in request_parameters(RESPONSES, MODEL, None, None, base_url=URL, extra={'include': []})
    for p in providers:
        await p.aclose()


def test_migration_preserves_unowned_legacy_observations():
    path = Path(__file__).resolve().parents[1] / 'alembic/versions/20261213_103_ai_model_capability_rejections.py'
    migration = runpy.run_path(str(path))
    engine = create_engine('sqlite:///:memory:')
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        AIModelCapability.__table__.create(conn)
        conn.execute(AIModelCapability.__table__.insert().values(base_url_hash='legacy', model=MODEL, supports_tools=False))
        migration['upgrade']()
        assert not conn.execute(select(AIModelCapabilityRejection)).all()
        migration['downgrade']()
        assert not inspect(conn).has_table(AIModelCapabilityRejection.__tablename__)
        assert conn.scalar(select(AIModelCapability.supports_tools)) is False
    engine.dispose()
