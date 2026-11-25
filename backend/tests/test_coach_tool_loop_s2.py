import asyncio
import json
from types import SimpleNamespace

import pytest

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.services.tool_registry import COACH_READ_TOOLS
from app.ai.protocols import CHAT_COMPLETIONS, RESPONSES, MESSAGES


def fake_provider(codec):
    return SimpleNamespace(
        codec=codec, model='fake-model', model_profile=resolve_profile('', 'fake-model'),
        record_last_usage=lambda **kwargs: None)


def call_event(call_id, query):
    return NormalizedEvent('ToolCallDone', {'id': call_id, 'name': 'search_notes',
                                            'arguments': {'query': query}})


@pytest.mark.asyncio
async def test_tool_receipt_is_durable_before_visible_success():
    observations = []
    calls = 0

    async def transport(provider, codec, body):
        nonlocal calls
        calls += 1
        if calls == 1:
            yield call_event('persisted-call', 'Tool Calling')
            yield NormalizedEvent('Stop', {'reason': 'tool_use'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '完成'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def executor(name, args):
        return {'results': [{'id': 1, 'title': 'one note'}]}

    async def persist(record):
        observations.append(('committed', record['call_id']))

    async for event in run_turn(
        provider=fake_provider(ChatCompletionsCodec()),
        messages=[{'role': 'user', 'content': '查笔记'}], system_prompt='system',
        user_id=1, execute=executor,
        enabled_tools={'search_notes': COACH_READ_TOOLS['search_notes']},
        stream_transport=transport, on_tool_receipt=persist,
    ):
        if isinstance(event, dict) and event.get('type') == 'tool_call_finished':
            observations.append(('visible', event['call_id']))
    assert observations == [('committed', 'persisted-call'), ('visible', 'persisted-call')]


async def collect(protocol, transport, executor, *, max_rounds=30, tools=None):
    items = []
    records = []
    codec = {CHAT_COMPLETIONS: ChatCompletionsCodec(),
             RESPONSES: ResponsesCodec(), MESSAGES: MessagesCodec()}[protocol]
    async for chunk in run_turn(
        provider=fake_provider(codec), messages=[{'role': 'user', 'content': '查笔记'}],
        system_prompt='system', user_id=13, execute=executor, max_rounds=max_rounds,
        enabled_tools=tools or {'search_notes': COACH_READ_TOOLS['search_notes']},
        stream_transport=transport, records=records,
    ):
        items.append(chunk)
    return items, records


@pytest.mark.asyncio
@pytest.mark.parametrize('protocol', [CHAT_COMPLETIONS, RESPONSES, MESSAGES])
async def test_one_call_and_vendor_specific_replay(protocol):
    requests = []

    async def stream(provider, codec, body):
        requests.append(body)
        if len(requests) == 1:
            yield call_event('call-1', '积分')
            yield NormalizedEvent('Stop', {'reason': 'tool_use'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '找到了'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def execute(name, args):
        return {'results': [{'id': 18, 'title': '积分'}]}

    items, records = await collect(protocol, stream, execute)
    assert '找到了' in items
    assert records[0]['status'] == 'ok'
    assert records[0]['call_id'] == 'call-1'
    assert any(isinstance(item, dict) and item.get('type') == 'tool_call_started' for item in items)
    assert requests[0]['tools']
    second = requests[1].get('messages') or requests[1].get('input')
    dump = json.dumps(second)
    assert 'call-1' in dump
    if protocol == MESSAGES:
        assert 'tool_use_id' in dump and 'tool_result' in dump
        assert 'tools' in requests[1]
    elif protocol == RESPONSES:
        assert 'function_call_output' in dump
        assert 'call_id' in dump
    else:
        assert 'tool_call_id' in dump


@pytest.mark.asyncio
async def test_duplicate_calls_only_run_once_concurrently():
    count = 0
    turns = 0

    async def stream(provider, codec, body):
        nonlocal turns
        turns += 1
        if turns == 1:
            yield call_event('first', '同一题')
            yield call_event('second', '同一题')
        else:
            yield NormalizedEvent('TextDelta', {'text': 'ok'})

    async def execute(name, args):
        nonlocal count
        count += 1
        await asyncio.sleep(0.01)
        return {'items': [1, 2]}

    _, records = await collect(CHAT_COMPLETIONS, stream, execute)
    assert count == 1
    assert [r['call_id'] for r in records] == ['first', 'second']
    assert sorted(r['status'] for r in records) == ['cached', 'ok']


@pytest.mark.asyncio
@pytest.mark.parametrize('protocol', [CHAT_COMPLETIONS, RESPONSES, MESSAGES])
async def test_round_limit_forces_last_answer_with_tool_choice_none(protocol):
    requests = []
    async def stream(provider, codec, body):
        requests.append(body)
        if body.get('tool_choice') == 'none' or body.get('tool_choice') == {'type': 'none'}:
            yield NormalizedEvent('TextDelta', {'text': '最终回答'})
        else:
            yield call_event('c-' + str(len(requests)), str(len(requests)))

    async def execute(name, args):
        return {'ok': True}

    items, records = await collect(protocol, stream, execute, max_rounds=30)
    assert len(records) == 30
    assert len(requests) == 31
    assert '最终回答' in items
    stopped = [p for p in items if isinstance(p, dict) and p.get('type') == 'loop_stopped']
    assert stopped == [{'type': 'loop_stopped', 'reason': 'max_rounds', 'rounds': 30}]
    if protocol == MESSAGES:
        assert requests[-1]['tool_choice'] == {'type': 'none'} and requests[-1]['tools']
    else:
        assert requests[-1]['tool_choice'] == 'none'


@pytest.mark.asyncio
async def test_invalid_params_are_returned_as_tool_errors_not_executed():
    reqs = []
    async def stream(provider, codec, body):
        reqs.append(body)
        if len(reqs) == 1:
            yield NormalizedEvent('ToolCallDone', {'id': 'bad', 'name': 'search_notes',
                                                    'arguments': {'user_id': 444, 'query': 'x'}})
        else:
            yield NormalizedEvent('TextDelta', {'text': '参数不合法'})
    async def execute(name, args):
        raise AssertionError('must not run')
    _, records = await collect(CHAT_COMPLETIONS, stream, execute)
    assert records[0]['status'] == 'error'
    assert 'ValidationError' in records[0]['result_text']


@pytest.mark.asyncio
async def test_anthropic_signed_thinking_stream_is_replayed_without_loss(monkeypatch):
    from app.ai.turn_runtime import _messages_http_stream, _assistant_turn
    from app.ai.codecs.base import ToolCallAssembler
    events = [
        {'type': 'content_block_start', 'index': 0,
         'content_block': {'type': 'thinking', 'thinking': ''}},
        {'type': 'content_block_delta', 'index': 0,
         'delta': {'type': 'thinking_delta', 'thinking': 'reason'}},
        {'type': 'content_block_delta', 'index': 0,
         'delta': {'type': 'signature_delta', 'signature': 'opaque-signature'}},
        {'type': 'content_block_stop', 'index': 0},
        {'type': 'content_block_start', 'index': 1,
         'content_block': {'type': 'tool_use', 'id': 'tool-1', 'name': 'search_notes'}},
        {'type': 'content_block_delta', 'index': 1,
         'delta': {'type': 'input_json_delta', 'partial_json': '{"query":"x"}'}},
        {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}},
    ]
    class Response:
        def raise_for_status(self):
            pass
        async def aiter_lines(self):
            for event in events:
                yield 'data: ' + json.dumps(event)
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
    class Client:
        def stream(self, *args, **kwargs):
            return Response()
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
    provider = SimpleNamespace(_http_client=lambda: Client(),
                               _messages_url=lambda: 'https://fake.example/v1/messages',
                               _headers=lambda: {})
    normalized = [x async for x in _messages_http_stream(provider, {}, MessagesCodec())]
    raw = [x.data['raw'] for x in normalized if x.type == 'Opaque']
    assert raw == [{'type': 'thinking', 'thinking': 'reason', 'signature': 'opaque-signature'}]
    calls = [x.data for x in normalized if x.type == 'ToolCallDone']
    turn = _assistant_turn(MESSAGES, 'claude-fake', '', calls, [{'raw': raw[0]}])
    message = MessagesCodec().replay_assistant(turn, model='claude-fake')[0]
    assert message['content'][0] == raw[0]
    assert message['content'][1] == {'type': 'tool_use', 'id': 'tool-1',
                                     'name': 'search_notes', 'input': {'query': 'x'}}
