"""Isolated budget and protocol regressions; no database or external requests."""
from types import SimpleNamespace

import httpx
import pytest

from app.ai.codecs.messages import MessagesCodec
from app.ai.codecs.responses import ResponsesCodec
from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.request_params import _UNSUPPORTED, seed_parameter_compatibility
from app.services.coach_chat_store import (
    estimate_tokens, estimate_wire_messages, plan_context_budget,
)


@pytest.fixture(autouse=True)
def isolated_compatibility_cache():
    saved = _UNSUPPORTED.copy()
    _UNSUPPORTED.clear()
    yield
    _UNSUPPORTED.clear()
    _UNSUPPORTED.update(saved)


@pytest.mark.parametrize('window', [8192, 16384, 1_000_000])
@pytest.mark.parametrize('tools', [[], [{'name': 'lookup', 'description': 'x' * 500}]])
def test_tool_declarations_are_charged_once(window, tools):
    profile = ModelProfile('relay', '', context_window=window, max_output=window)
    provider = SimpleNamespace(model_profile=profile)
    current = {'role': 'user', 'content': 'question'}
    plan = plan_context_budget(provider, 'system', current, tool_declarations=tools)
    guard = (window * 2 + 99) // 100
    prompt = estimate_tokens('system') + estimate_wire_messages([current])
    assert plan.fixed == prompt + plan.tool_tokens + guard + 32
    budget = compute_budget(profile, input_tokens=prompt, tool_tokens=plan.tool_tokens)
    assert budget.safety_margin == guard
    assert prompt + plan.tool_tokens + guard + budget.output_limit == window


def rejected(field, status=400):
    request = httpx.Request('POST', 'https://phase2.example/v1/responses')
    response = httpx.Response(status, request=request,
                              json={'error': {'message': f'unsupported parameter: {field}'}})
    return httpx.HTTPStatusError(f'unsupported parameter: {field}', request=request, response=response)


class Relay:
    def __init__(self):
        self.calls = []

    async def create(self, **body):
        self.calls.append(body)
        for field in ('include', 'store'):
            if field in body:
                raise rejected(field)
        async def events():
            yield {'type': 'response.output_text.delta', 'delta': 'ok'}
        return events()


def response_body(codec, base_url='https://phase2.example/v1'):
    return codec.build_request(model='relay', messages=[], tools=[],
                               profile=ModelProfile('relay', ''), base_url=base_url)


@pytest.mark.asyncio
async def test_responses_optional_learning_is_read_by_next_round_and_codec():
    relay = Relay()
    client = SimpleNamespace(responses=relay, base_url='https://phase2.example/v1/')
    codec = ResponsesCodec()
    assert [e.data['text'] async for e in codec.stream(client, response_body(codec))] == ['ok']
    assert len(relay.calls) == 3
    fresh = ResponsesCodec()
    body = response_body(fresh)
    assert 'include' not in body and 'store' not in body
    assert [e.data['text'] async for e in fresh.stream(client, body)] == ['ok']
    assert len(relay.calls) == 4
    assert 'include' in response_body(fresh, 'https://other.example/v1')


def test_persistent_optional_rejections_are_applied():
    seed_parameter_compatibility('responses', 'relay', 'https://phase2.example/v1',
                                 ['store', 'include'])
    body = response_body(ResponsesCodec())
    assert 'store' not in body and 'include' not in body


def test_messages_usage_snapshots_replace_cumulative_output_preserve_input():
    codec = MessagesCodec()
    start = codec.parse_event({'type': 'message_start', 'message': {'usage': {
        'input_tokens': 40, 'output_tokens': 1, 'cache_read_input_tokens': 20}}})
    delta = codec.parse_event({'type': 'message_delta', 'usage': {'output_tokens': 6}, 'delta': {}})
    final = codec.parse_event({'type': 'message_delta', 'usage': {'output_tokens': 9},
                              'delta': {'stop_reason': 'end_turn'}})
    usages = [e.data for events in (start, delta, final) for e in events if e.type == 'Usage']
    assert usages[-1] == {'input_tokens': 40, 'output_tokens': 9, 'cached_input_tokens': 20}
    assert final[-1].type == 'Stop'
    assert usages[0]['output_tokens'] == 1  # emitted snapshots must not be mutated
    reset = codec.parse_event({'type': 'message_start', 'message': {'usage': {'input_tokens': 2}}})
    assert reset[0].data == {'input_tokens': 2, 'output_tokens': 0, 'cached_input_tokens': 0}


@pytest.mark.parametrize('status', [401, 403, 429, 500])
@pytest.mark.asyncio
async def test_responses_optional_retry_preserves_http_failure_contract(status):
    calls = []
    async def create(**body):
        calls.append(body)
        raise rejected('include', status)
    codec = ResponsesCodec()
    client = SimpleNamespace(responses=SimpleNamespace(create=create), base_url='https://phase2.example/v1')
    with pytest.raises(httpx.HTTPStatusError) as caught:
        _ = [e async for e in codec.stream(client, response_body(codec))]
    assert caught.value.response.status_code == status
    assert len(calls) == 1
    assert not _UNSUPPORTED


@pytest.mark.asyncio
async def test_responses_never_retries_after_output():
    calls = []
    async def create(**body):
        calls.append(body)
        async def events():
            yield {'type': 'response.output_text.delta', 'delta': 'partial'}
            raise rejected('include')
        return events()
    codec = ResponsesCodec()
    client = SimpleNamespace(responses=SimpleNamespace(create=create), base_url='https://phase2.example/v1')
    with pytest.raises(httpx.HTTPStatusError):
        _ = [e async for e in codec.stream(client, response_body(codec))]
    assert len(calls) == 1
    assert not _UNSUPPORTED


@pytest.mark.parametrize('window', [8192, 16384, 1_000_000])
@pytest.mark.asyncio
async def test_unmodified_runtime_guard_accepts_tools_with_33_output_tokens(window, monkeypatch):
    from app.ai import turn_runtime as runtime
    from app.ai.codecs.base import NormalizedEvent
    from app.services.tool_registry import COACH_READ_TOOLS, coach_tool_schema
    spec = COACH_READ_TOOLS['search_notes']
    declarations = [coach_tool_schema(spec, 'responses')]
    tool_tokens = runtime._tool_tokens(declarations)
    guard = (window * 2 + 99) // 100
    monkeypatch.setattr(runtime, '_estimate', lambda *args: window - guard - tool_tokens - 33)
    async def no_summary(*args):
        return args[1], 0
    monkeypatch.setattr(runtime, 'compact_plain_history_with_ai', no_summary)
    bodies = []
    async def transport(provider, codec, body):
        bodies.append(body)
        yield NormalizedEvent('TextDelta', {'text': 'fits'})
        yield NormalizedEvent('Stop', {'reason': 'end'})
    async def execute(*args):
        pytest.fail('No tool execution expected for a final answer')
    provider = SimpleNamespace(codec=ResponsesCodec(), model='relay', base_url='',
                               model_profile=ModelProfile('relay', '', context_window=window, max_output=window))
    events = [e async for e in runtime.run_turn(
        provider=provider, messages=[{'role': 'user', 'content': 'q'}], system_prompt='s',
        user_id=1, execute=execute, enabled_tools={'search_notes': spec}, stream_transport=transport)]
    assert 'fits' in events
    assert bodies[0]['max_output_tokens'] == 33
