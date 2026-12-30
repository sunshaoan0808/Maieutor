"""Offline GenerateContent contracts: exercise SDK serialization with a fake transport."""
import json
from collections import OrderedDict
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from google.genai import types

from app.ai.codecs import GeminiCodec
from app.ai.codecs.base import AssistantTurn
from app.ai.codecs.gemini import gemini_tool_schema
from app.ai.factory import AIProviderFactory
from app.ai.model_profile import resolve_profile
from app.ai.protocol_adapters import ResponsesAdapter
from app.ai.protocols import GEMINI_GENERATE_CONTENT
from app.ai.tool_compat import CapabilityScope, provider_tools_available
from app.ai.turn_runtime import request_action_candidate, run_turn
from app.services.tool_registry import COACH_READ_TOOLS, coach_tools_for_skill


MODEL = 'gemini-3-test'
PROMPT = [{'role': 'user', 'content': '查笔记'}]
SEARCH = COACH_READ_TOOLS['search_notes']


def _candidate(*parts, reason=None):
    candidate = {'index': 0, 'content': {'role': 'model', 'parts': list(parts)}}
    if reason:
        candidate['finishReason'] = reason
    return {'candidates': [candidate]}


@asynccontextmanager
async def _provider(*rounds):
    requests = []

    def reply(request):
        assert request.url.path == f'/fixture/v1beta/models/{MODEL}:streamGenerateContent'
        requests.append(json.loads(request.content))
        chunks = rounds[len(requests) - 1]
        if isinstance(chunks, httpx.Response):
            return chunks
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
                              text=''.join(f'data: {json.dumps(c)}\n\n' for c in chunks))

    with patch('app.ai.gemini_provider.create_ai_http_transport', return_value=httpx.MockTransport(reply)):
        provider = AIProviderFactory.create_provider_from_settings(
            provider_name='fixture', api_protocol=GEMINI_GENERATE_CONTENT, model=MODEL,
            base_url='https://relay.invalid/fixture/v1beta/models', api_key='fixture', max_output_tokens=4000)
        try:
            yield provider, requests
        finally:
            await provider.aclose()


@pytest.mark.asyncio
async def test_native_loop_round_trips_signed_parallel_and_sequential_calls():
    first = [
        {'thought': True, 'text': 'hidden', 'thoughtSignature': 'c2ln'},
        {'text': '查询中'},
        {'functionCall': {'name': 'search_notes', 'args': {'query': '向量'}}, 'thoughtSignature': 'AP8='},
        {'functionCall': {'id': 'external', 'name': 'search_notes', 'args': {'query': '标量'}}},
    ]
    second = [{'functionCall': {'name': 'get_profile', 'args': {}}, 'thoughtSignature': 'c2lnMg=='}]
    final = _candidate({'text': '完成'}, reason='STOP')
    final['usageMetadata'] = {'promptTokenCount': 20, 'candidatesTokenCount': 5, 'thoughtsTokenCount': 3,
                              'toolUsePromptTokenCount': 2, 'totalTokenCount': 30}
    execute = AsyncMock(side_effect=lambda name, args: {'result': args.get('query', 'profile')})
    records = []
    async with _provider([_candidate(*first[:3]), _candidate(first[3]), _candidate(reason='STOP')],
                         [_candidate(*second, reason='STOP')], [final]) as (provider, requests):
        assert provider.supports_tool_calling() and not provider.supports_native_web_search()
        assert isinstance(provider.codec, GeminiCodec)
        items = [item async for item in run_turn(
            provider=provider, messages=PROMPT, system_prompt='教练', user_id=9, execute=execute,
            records=records, reasoning_effort='low', max_rounds=2,
            enabled_tools={'search_notes': SEARCH, 'get_profile': COACH_READ_TOOLS['get_profile']})]
        usage = provider.get_last_usage()
    assert [i for i in items if isinstance(i, str)] == ['查询中', '完成']
    assert len(requests) == 3 and execute.await_count == 3
    assert len({r['call_id'] for r in records}) == 3 and records[1]['call_id'] == 'external'
    thinking_items = [i for i in items if isinstance(i, dict) and i.get('type') == 'thinking_delta']
    non_thinking_items = [i for i in items if not (isinstance(i, dict) and i.get('type') == 'thinking_delta')]
    assert thinking_items == [{'type': 'thinking_delta', 'text': 'hidden'}]
    assert 'hidden' not in str(non_thinking_items + records) and 'AP8=' not in str(items + records) and 'c2ln' not in str(items + records)
    assert usage['input_tokens'] == 22 and usage['output_tokens'] == 8 and usage['total_tokens'] == 30
    assert requests[0]['systemInstruction']['parts'] == [{'text': '教练'}]
    assert requests[0]['contents'] == [{'role': 'user', 'parts': [{'text': '查笔记'}]}]
    declarations = types.Tool.model_validate(requests[0]['tools'][0]).function_declarations
    assert [d.name for d in declarations] == ['search_notes', 'get_profile']
    assert declarations[0].parameters_json_schema['additionalProperties'] is False
    assert declarations[1].parameters_json_schema is None
    assert requests[0]['generationConfig']['maxOutputTokens'] == 4000
    assert types.ThinkingConfig.model_validate(requests[0]['generationConfig']['thinkingConfig']).thinking_budget == 1024
    assert 'temperature' not in requests[0]['generationConfig']
    assert [r['toolConfig']['functionCallingConfig']['mode'] for r in requests] == ['AUTO', 'AUTO', 'NONE']
    history = requests[2]['contents']
    assert history[:3] == requests[1]['contents']
    assert [m['role'] for m in history] == ['user', 'model', 'user', 'model', 'user']
    assert history[1]['parts'] == first and history[3]['parts'] == second
    a, b = [p['functionResponse'] for p in history[2]['parts']]
    assert 'id' not in a and a['name'] == 'search_notes' and '向量' in a['response']['output']
    assert b['id'] == 'external' and '标量' in b['response']['output']
    assert history[4]['parts'][0]['functionResponse']['name'] == 'get_profile'


@pytest.mark.asyncio
async def test_question_candidate_preserves_nested_arguments_and_plain_text_fallback():
    spec = COACH_READ_TOOLS['present_question_set']
    args = {'questions': [{'text': '哪个是质数？', 'format': 'single_choice', 'options': ['4', '5', '6']}]}
    call = {'functionCall': {'name': spec.name, 'args': args}, 'thoughtSignature': 'AA=='}
    text = json.dumps(args, ensure_ascii=False)
    async with _provider([_candidate(call, reason='STOP')], [_candidate({'text': text}, reason='STOP')]) as (provider, requests):
        for result in (args, text):
            assert await request_action_candidate(provider, spec, message='出一道题', instructions='不要揭答') == result
    assert len(requests) == 2
    for request in requests:
        assert [d['name'] for d in request['tools'][0]['functionDeclarations']] == [spec.name]


@pytest.mark.asyncio
async def test_no_tools_multimodal_and_direct_stream_usage():
    last = _candidate({'text': '片段'}, reason='MAX_TOKENS')
    last['usageMetadata'] = {'promptTokenCount': 9, 'cachedContentTokenCount': 5, 'candidatesTokenCount': 2}
    messages = [{'role': 'system', 'content': '看图'}, {'role': 'user', 'content': [
        {'type': 'input_text', 'text': '图示'}, {'type': 'input_image', 'image_url': 'data:image/png;base64,YWJj'}]}]
    async with _provider([last], [last], [_candidate({'text': 'ok'}, reason='STOP')]) as (provider, requests):
        codec = GeminiCodec()
        body = codec.build_request(model=MODEL, profile=provider.model_profile, messages=messages,
                                   tools=[], tool_choice='none')
        events = [e async for e in codec.stream(provider.client, body)]
        assert [e.data for e in events if e.type == 'Usage'] == [
            {'input_tokens': 9, 'output_tokens': 2, 'total_tokens': 11, 'cached_input_tokens': 5}]
        assert [e.data['reason'] for e in events if e.type == 'Stop'] == ['max_tokens']
        assert [e.data['text'] for e in events if e.type == 'TextDelta'] == ['片段']
        assert [c async for c in provider.chat_stream(PROMPT)] == ['片段']
        assert provider.last_response_truncated and provider.get_last_usage()['total_tokens'] == 11
        assert [c async for c in provider.chat_stream(PROMPT)] == ['ok']
        assert not provider.last_response_truncated and provider.get_last_usage() == {}
    assert all('tools' not in r and 'toolConfig' not in r for r in requests)
    image = types.Part.model_validate(requests[0]['contents'][0]['parts'][1]).inline_data
    assert image.data == b'abc' and image.mime_type == 'image/png'
    downgraded = codec.build_request(model=MODEL, messages=messages, tools=[],
                                     profile=resolve_profile('', MODEL, user={'supports_images': False}))
    assert '无法看图' in downgraded['contents'][0].parts[1].text


@pytest.mark.asyncio
async def test_chat_history_conversion_schema_budget_and_cross_model_replay(monkeypatch):
    monkeypatch.setattr('app.config.settings.CHAT_QUESTION_SETS_ENABLED', True)
    tools = [gemini_tool_schema(spec) for spec in coach_tools_for_skill(None).values()]
    messages = [*PROMPT, {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': id_, 'type': 'function', 'function': {'name': 'search_notes', 'arguments': json.dumps({'query': id_})}}
        for id_ in ('a', 'b')]}, {'role': 'tool', 'tool_call_id': 'b', 'content': 'B'},
        {'role': 'tool', 'tool_call_id': 'a', 'content': 'A'}]
    original = deepcopy(messages)
    profile = resolve_profile('', MODEL, user={'context_window': 1000, 'max_output': 900})
    codec = GeminiCodec()
    body = codec.build_request(model=MODEL, profile=profile, messages=messages, tools=tools,
                               tool_choice='required', input_tokens=500, tool_tokens=200)
    assert messages == original
    async with _provider([_candidate({'text': '已读'}, reason='STOP')]) as (provider, requests):
        events = [e async for e in codec.stream(provider, body)]
    assert not any(e.type == 'ToolCallDone' for e in events)
    request = requests[0]
    assert request['generationConfig']['maxOutputTokens'] == 280
    assert request['toolConfig']['functionCallingConfig']['mode'] == 'ANY'
    declarations = {d.name: d for d in types.Tool.model_validate(request['tools'][0]).function_declarations}
    schema = declarations['present_question_set'].parameters_json_schema
    assert '$defs' not in schema
    assert '$ref' not in json.dumps(schema)
    question_item = schema['properties']['questions']['items']
    assert question_item['type'] == 'object' and 'text' in question_item['properties']
    assert [p['functionResponse']['response']['output'] for p in request['contents'][-1]['parts']] == ['A', 'B']
    with pytest.raises(ValueError, match='nonempty'):
        codec.build_request(model=MODEL, profile=profile, messages=PROMPT, tools=[], tool_choice='required')
    with pytest.raises(ValueError, match='No output'):
        codec.build_request(model=MODEL, profile=profile, messages=PROMPT, tools=[], input_tokens=980)
    with pytest.raises(ValueError, match='Missing Gemini'):
        codec.build_request(model=MODEL, profile=profile, messages=messages[:-1], tools=tools)
    turn = AssistantTurn(GEMINI_GENERATE_CONTENT, MODEL, text='visible',
                         opaque=[{'raw': {'text': 'hidden', 'thought_signature': 'c2ln'}}])
    assert codec.replay_assistant(turn, model='other') == [{'role': 'assistant', 'content': 'visible'}]


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['MAX_TOKENS', 'SAFETY', 'MALFORMED_FUNCTION_CALL', None])
async def test_incomplete_or_blocked_batch_never_executes(reason):
    execute = AsyncMock()
    call = {'functionCall': {'name': 'search_notes', 'args': {}}}
    async with _provider([_candidate(call), _candidate(reason=reason)]) as (provider, requests):
        stream = run_turn(provider=provider, messages=PROMPT, system_prompt='教练', user_id=9,
                          execute=execute, enabled_tools={'search_notes': SEARCH})
        if reason in ('MAX_TOKENS', 'SAFETY'):
            _ = [item async for item in stream]
            assert provider.last_response_truncated == (reason == 'MAX_TOKENS')
        else:
            with pytest.raises(ValueError, match='Gemini'):
                _ = [item async for item in stream]
    assert len(requests) == 1
    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_signed_part_prevents_retry_and_an_interrupted_batch_is_closed():
    from google.genai.errors import ClientError

    closed = []

    async def interrupted(**kwargs):
        assert kwargs['config'].automatic_function_calling.disable
        try:
            yield _candidate({'functionCall': {'name': 'search_notes', 'args': {}}, 'thoughtSignature': 'AA=='})
            raise ClientError(400, {'error': {'message': 'Function calling is not supported'}})
        finally:
            closed.append(True)

    async with _provider() as (provider, requests):
        execute, provider._on_tool_unsupported = AsyncMock(), AsyncMock()
        provider.client.aio.models.generate_content_stream = interrupted
        with pytest.raises(ClientError):
            _ = [x async for x in run_turn(provider=provider, messages=PROMPT, system_prompt='教练',
                 user_id=1, execute=execute, enabled_tools={'search_notes': SEARCH})]
        assert closed == [True] and requests == []
        execute.assert_not_awaited()
        provider._on_tool_unsupported.assert_not_awaited()


@pytest.mark.asyncio
async def test_parameter_rejection_retries_once_with_same_tools_and_no_sdk_execution(monkeypatch):
    monkeypatch.setattr('app.ai.tool_compat._PARAM_UNSUPPORTED', OrderedDict())
    error = httpx.Response(400, json={'error': {'code': 400, 'message': 'Unknown name "thinkingConfig"'}})
    async with _provider(error, [_candidate({'text': 'ok'}, reason='STOP')]) as (provider, requests):
        execute = AsyncMock()
        output = [x async for x in run_turn(provider=provider, messages=PROMPT, system_prompt='教练',
                  user_id=1, execute=execute, enabled_tools={'search_notes': SEARCH}, reasoning_effort='low')]
    assert output == ['ok'] and requests[0]['tools'] == requests[1]['tools']
    assert 'thinkingConfig' in requests[0]['generationConfig']
    assert 'thinkingConfig' not in requests[1]['generationConfig']
    execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_tools_rejected_rebuilds_a_plain_request(monkeypatch):
    monkeypatch.setattr('app.ai.tool_compat._TOOL_UNSUPPORTED', OrderedDict())
    error = httpx.Response(400, json={'error': {'code': 400, 'message': 'Function calling is not supported'}})
    async with _provider(error, [_candidate({'text': '普通回答'}, reason='STOP')]) as (provider, requests):
        provider._on_tool_unsupported = AsyncMock()
        execute = AsyncMock(return_value={'items': []})
        output = [x async for x in run_turn(provider=provider, messages=PROMPT, system_prompt='教练',
                  user_id=1, execute=execute, enabled_tools={'search_notes': SEARCH})]
        provider._on_tool_unsupported.assert_awaited_once()
    assert len(requests) == 2 and requests[0]['tools']
    assert not {'tools', 'toolConfig'}.intersection(requests[1])
    assert output[-1] == '普通回答' and output[0]['type'] == 'tool_fallback_notice'


def _status_error(status, message='This model does not support tools'):
    response = httpx.Response(status, request=httpx.Request('POST', 'https://fixture.invalid/responses'),
                              json={'error': {'message': message}})
    return httpx.HTTPStatusError('unsupported tools', request=response.request, response=response)


@pytest.mark.asyncio
@pytest.mark.parametrize('error', [httpx.ConnectError('Connection error'), TimeoutError('upstream request failed'),
                                   RuntimeError('upstream_error'), _status_error(500), _status_error(429)])
async def test_responses_network_failures_do_not_disable_tools_or_replay(error):
    provider = ResponsesAdapter.__new__(ResponsesAdapter)
    provider.base_url, provider.model, provider._hosted_web_search = 'https://fixture.invalid', 'fixture', False
    provider.capability_scope = CapabilityScope.temporary()

    async def failed(*args, **kwargs):
        raise error
        yield

    provider._auto_search_responses = provider._stream_responses_hosted_web_search = failed
    for stream in (provider.chat_stream_auto_web_search, provider.chat_stream_with_web_search):
        with pytest.raises(type(error)) as caught:
            _ = [item async for item in stream(PROMPT)]
        assert caught.value is error
    assert provider_tools_available(provider)


@pytest.mark.asyncio
@pytest.mark.parametrize('hosted', [True, False])
async def test_responses_only_explicit_function_rejection_can_disable_functions(hosted):
    provider = ResponsesAdapter.__new__(ResponsesAdapter)
    provider.base_url, provider.model, provider._hosted_web_search = 'https://fixture.invalid', 'fixture', hosted
    provider._uses_official_openai_api = lambda: True
    provider.capability_scope = CapabilityScope.temporary()
    provider._on_tool_unsupported = AsyncMock()

    async def rejected(*args, **kwargs):
        raise _status_error(400, 'web_search is unsupported' if hosted else 'Tools are not supported')
        yield

    async def plain(*args):
        yield 'plain'

    provider._auto_search_responses = provider._stream_responses_hosted_web_search = rejected
    provider.chat_stream = plain
    chunks = [item async for item in provider.chat_stream_auto_web_search(PROMPT)]
    assert chunks[-1] == 'plain'
    assert provider_tools_available(provider) is hosted
    assert provider._on_tool_unsupported.await_count == (0 if hosted else 1)
