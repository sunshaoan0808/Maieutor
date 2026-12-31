"""Regression contracts for relay argument loss and repeated tool failures."""
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent, ToolCallAssembler, _parse_tool_arguments
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.services.material_image_service import rewrite_material_image_links
from app.services.tool_registry import (
    AssociationArguments, COACH_READ_TOOLS, ListArguments, MaterialImageListArguments,
    MaterialReadArguments, ReadConversationArguments, SearchArguments,
    SearchConversationArguments, WebSearchArguments,
)


def assemble(codec, events):
    assembler = ToolCallAssembler()
    output = []
    for event in events:
        output.extend(assembler.accept(codec.parse_event(event)))
    return [event.data for event in output if event.type == 'ToolCallDone']


@pytest.mark.parametrize('ending', [{}, {'arguments': ''}, {'arguments': '{}'}, {'arguments': None}])
def test_responses_empty_done_preserves_deltas(ending):
    calls = assemble(ResponsesCodec(), [
        {'type': 'response.output_item.added', 'output_index': 2,
         'item': {'type': 'function_call', 'call_id': 'c', 'name': 'read_material'}},
        {'type': 'response.function_call_arguments.delta', 'output_index': 2, 'delta': '{"material_id":'},
        {'type': 'response.function_call_arguments.delta', 'output_index': 2, 'delta': '94}'},
        {'type': 'response.output_item.done', 'output_index': 2,
         'item': {'type': 'function_call', 'call_id': 'c', 'name': 'read_material', **ending}},
        {'type': 'response.completed'},
    ])
    assert calls == [{'id': 'c', 'name': 'read_material', 'arguments': {'material_id': 94}}]


@pytest.mark.parametrize('item_done', [False, True])
def test_responses_arguments_done_survives_empty_or_absent_item_done(item_done):
    events = [
        {'type': 'response.output_item.added', 'output_index': 0,
         'item': {'type': 'function_call', 'id': 'fallback-id', 'name': 'read_material'}},
        {'type': 'response.function_call_arguments.done', 'output_index': 0,
         'item_id': 'fallback-id', 'arguments': '{"material_id":94}'},
    ]
    if item_done:
        events.append({'type': 'response.output_item.done', 'output_index': 0,
                       'item': {'type': 'function_call', 'id': 'fallback-id',
                                'name': 'read_material', 'arguments': ''}})
    events.append({'type': 'response.completed'})
    assert assemble(ResponsesCodec(), events) == [
        {'id': 'fallback-id', 'name': 'read_material', 'arguments': {'material_id': 94}}]


@pytest.mark.parametrize(('raw', 'expected'), [
    ('{}{"material_id": 94, "offset": 0}', {'material_id': 94, 'offset': 0}),
    ('{"a":1}{"a":1}', {'a': 1}),
    ('{"a":1}garbage', {'a': 1}),
    ('{"a":1}{}', {'a': 1}),
    ('{}{}', {}),
    ('{"a":{"nested":1}}{"a":2}', {'a': 2}),
    (json.dumps('{"material_id": 94}'), {'material_id': 94}),
])
def test_relay_json_recovery(raw, expected):
    calls = assemble(ResponsesCodec(), [
        {'type': 'response.output_item.done', 'output_index': 0,
         'item': {'type': 'function_call', 'call_id': 'c', 'name': 'read_material', 'arguments': raw}},
    ])
    assert calls == [{'id': 'c', 'name': 'read_material', 'arguments': expected}]


@pytest.mark.parametrize('raw', ['[]', '"not-json"', '{"material_id":', 'garbage'])
def test_invalid_json_is_flagged_with_bounded_preview(raw):
    assembler = ToolCallAssembler()
    result = assembler.accept([NormalizedEvent('ToolCallDone', {
        'id': 'c', 'name': 'read_material', 'arguments': raw})])[0].data
    assert result['arguments_parse_error']
    assert result['raw_arguments_preview'] == raw[:200]


@pytest.mark.parametrize('raw', [None, '', ' ', {}])
def test_empty_arguments_are_not_json_parse_errors(raw):
    assert _parse_tool_arguments(raw) == ({}, False)


def test_messages_initial_input_without_deltas():
    assert assemble(MessagesCodec(), [
        {'type': 'content_block_start', 'index': 1,
         'content_block': {'type': 'tool_use', 'id': 'c', 'name': 'read_material',
                           'input': {'material_id': 94}}},
        {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}},
    ]) == [{'id': 'c', 'name': 'read_material', 'arguments': {'material_id': 94}}]


def test_responses_start_arguments_are_fallback_not_delta_prefix():
    events = [
        {'type': 'response.output_item.added', 'output_index': 0,
         'item': {'type': 'function_call', 'id': 'c', 'name': 'read_material',
                  'arguments': '{"material_id":1}'}},
        {'type': 'response.completed'},
    ]
    assert assemble(ResponsesCodec(), events)[0]['arguments'] == {'material_id': 1}
    events.insert(1, {'type': 'response.function_call_arguments.delta', 'output_index': 0,
                      'delta': '{"material_id":94}'})
    assert assemble(ResponsesCodec(), events)[0]['arguments'] == {'material_id': 94}


CLAMPS = [
    (MaterialReadArguments, {'material_id': 94, 'offset': 0}, 'length', 10000),
    (SearchArguments, {'query': 'test'}, 'limit', 10),
    (ListArguments, {}, 'limit', 10),
    (AssociationArguments, {'text': 'test'}, 'limit', 10),
    (WebSearchArguments, {'query': 'test'}, 'limit', 10),
    (MaterialImageListArguments, {}, 'limit', 30),
    (SearchConversationArguments, {'query': 'test'}, 'limit', 10),
    (ReadConversationArguments, {'conversation_id': 1}, 'max_messages', 20),
]


@pytest.mark.parametrize(('model', 'kwargs', 'field', 'maximum'), CLAMPS)
def test_read_argument_caps(model, kwargs, field, maximum):
    assert getattr(model(**kwargs, **{field: maximum + 5000}), field) == maximum


@pytest.mark.parametrize(('model', 'kwargs', 'field', 'maximum'), CLAMPS)
@pytest.mark.parametrize('invalid', [True, False, 0, -1, '15000', 15000.0, None])
def test_clamping_does_not_accept_invalid_numbers(model, kwargs, field, maximum, invalid):
    with pytest.raises(ValidationError):
        model(**kwargs, **{field: invalid})


def test_read_material_schema_is_explicit():
    schema = MaterialReadArguments.model_json_schema()
    assert schema['required'] == ['material_id']
    assert schema['properties']['length']['maximum'] == 10000


@pytest.mark.asyncio
@pytest.mark.parametrize('codec', [ChatCompletionsCodec(), ResponsesCodec(), MessagesCodec()])
async def test_disabled_tool_retry_guard_finishes_with_answer(codec, caplog):
    requests, records = [], []
    provider = SimpleNamespace(codec=codec, model='fake-model',
                               model_profile=resolve_profile('', 'fake-model'))

    async def transport(provider, codec, body):
        requests.append(body)
        prompt = body.get('system') or body.get('messages') or body.get('input')
        if '部分工具连续失败已停用' in json.dumps(prompt, ensure_ascii=False):
            assert not body.get('tools') or body.get('tool_choice') in ('none', {'type': 'none'})
            yield NormalizedEvent('TextDelta', {'text': '最终回答：部分资料未能读取。'})
            return
        # Deliberately ignore removed tools and tool_choice:none until steered.
        yield NormalizedEvent('ToolCallDone', {
            'id': f'c{len(requests)}', 'name': 'read_material', 'arguments': {},
            'arguments_parse_error': True})

    async def execute(*args):
        raise AssertionError('invalid calls must not execute')

    output = [event async for event in run_turn(
        provider=provider, messages=[{'role': 'user', 'content': '读资料'}],
        system_prompt='system', user_id=1, execute=execute,
        enabled_tools={'read_material': COACH_READ_TOOLS['read_material']},
        stream_transport=transport, records=records)]
    assert len(requests) == 5
    assert len(records) == 4
    assert '停用，请勿再次调用' in records[-1]['result_text']
    assert 'JSON' not in records[-1]['result_text']
    assert json.loads(records[-1]['result_text'])['error'] == 'tool_disabled_after_repeated_errors'
    assert any(isinstance(event, str) and '最终回答' in event for event in output)
    assert {'type': 'loop_stopped', 'reason': 'tool_failure_loop', 'rounds': 4} in output
    assert 'tool_argument_error' in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('case', ['validation', 'unsupported', 'exception'])
async def test_safe_actionable_tool_errors(case, caplog):
    records = []
    codec = ResponsesCodec()
    provider = SimpleNamespace(codec=codec, model='fake-model',
                               model_profile=resolve_profile('', 'fake-model'))
    count = 0

    async def transport(*args):
        nonlocal count
        count += 1
        if count == 1:
            yield NormalizedEvent('ToolCallDone', {
                'id': 'c', 'name': 'unknown' if case == 'unsupported' else 'read_material',
                'arguments': ({'material_id': 94} if case == 'exception' else
                              {'secret-extra-field': 'secret-input-value'})})
        else:
            yield NormalizedEvent('TextDelta', {'text': '回答'})

    async def execute(*args):
        raise RuntimeError('secret-upstream-value')

    _ = [event async for event in run_turn(
        provider=provider, messages=[{'role': 'user', 'content': '读取'}],
        system_prompt='system', user_id=1, execute=execute,
        enabled_tools={'read_material': COACH_READ_TOOLS['read_material']},
        stream_transport=transport, records=records)]
    error = json.loads(records[0]['result_text'])
    assert 'secret' not in records[0]['result_text'] + caplog.text
    if case == 'validation':
        assert 'material_id: missing' in error['message']
        assert '参数校验失败' in error['message']
    elif case == 'unsupported':
        assert '当前不可用，请勿继续调用' in error['message']
    else:
        assert error['message'] == '工具执行失败，请换一种方式查询或直接基于已有信息回答。'


@pytest.mark.asyncio
async def test_two_disabled_hits_stop_even_with_other_successful_calls():
    records, requests = [], []
    provider = SimpleNamespace(codec=ResponsesCodec(), model='fake-model',
                               model_profile=resolve_profile('', 'fake-model'))

    async def transport(provider, codec, body):
        requests.append(body)
        if body.get('tool_choice') == 'none':
            yield NormalizedEvent('TextDelta', {'text': '最终回答'})
            return
        yield NormalizedEvent('ToolCallDone', {
            'id': f'bad-{len(requests)}', 'name': 'read_material', 'arguments': {}})
        yield NormalizedEvent('ToolCallDone', {
            'id': f'good-{len(requests)}', 'name': 'search_materials',
            'arguments': {'query': str(len(requests))}})

    async def execute(name, args):
        assert name == 'search_materials'
        return {'results': []}

    output = [event async for event in run_turn(
        provider=provider, messages=[{'role': 'user', 'content': '读资料'}],
        system_prompt='system', user_id=1, execute=execute,
        enabled_tools={name: COACH_READ_TOOLS[name]
                       for name in ('read_material', 'search_materials')},
        stream_transport=transport, records=records)]
    assert len(requests) == 6
    assert len(records) == 10
    assert sum('tool_disabled_after_repeated_errors' in r['result_text'] for r in records) == 2
    assert '最终回答' in output
    assert {'type': 'loop_stopped', 'reason': 'tool_failure_loop', 'rounds': 5} in output


def test_regular_local_image_link_rewrite():
    assert rewrite_material_image_links(94, '[原始 SVG 矢量图](images/01/fig1-1.svg)') == (
        '[原始 SVG 矢量图](/api/materials/94/assets/images/01/fig1-1.svg)')


@pytest.mark.parametrize('target', [
    'https://github.com/a/b.md', 'http://example.com/image.svg',
    'https://example.com/image.png', 'data:image/svg+xml;base64,AAAA',
    'mailto:a.svg', '#figure.svg', '/api/materials/94/file',
    '//example.com/image.png', 'chapter1.md',
])
def test_nonlocal_or_nonimage_links_untouched(target):
    text = f'[原始章节]({target})'
    assert rewrite_material_image_links(94, text) == text


def test_fenced_links_and_mixed_image_syntax():
    text = ('[svg](images/a.svg)\n![png](images/b.png)\n![[images/c.jpg]]\n'
            '```md\n[code](images/d.svg)\n```\n~~~\n[x](images/e.svg)\n~~~')
    rewritten = rewrite_material_image_links(94, text)
    assert '[svg](/api/materials/94/assets/images/a.svg)' in rewritten
    assert '![png](/api/materials/94/assets/images/b.png)' in rewritten
    assert '![](/api/materials/94/assets/images/c.jpg)' in rewritten
    assert '[code](images/d.svg)' in rewritten
    assert '[x](images/e.svg)' in rewritten
