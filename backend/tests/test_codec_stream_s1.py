import json
import pytest
from app.ai.codecs import ChatCompletionsCodec, ResponsesCodec, MessagesCodec
from app.ai.codecs.base import ToolCallAssembler, NormalizedEvent
from app.ai.model_profile import resolve_profile


@pytest.mark.parametrize('codec,tools', [
    (ChatCompletionsCodec(), [{'type': 'function', 'function': {'name': 'search', 'parameters': {}}}]),
    (ResponsesCodec(), [{'type': 'function', 'name': 'search', 'parameters': {}}]),
    (MessagesCodec(), [{'name': 'search', 'input_schema': {}}]),
])
def test_multi_round_shared_tool_call_contract(codec, tools):
    profile = resolve_profile('https://relay.invalid', 'relay-model')
    first = codec.build_request(model='relay-model', messages=[{'role': 'user', 'content': 'hi'}],
                                tools=tools, profile=profile, tool_choice='auto')
    assert first.get('tools') == tools
    final = codec.build_request(model='relay-model', messages=[{'role': 'user', 'content': 'hi'}],
                                tools=tools, profile=profile, tool_choice='none')
    assert final.get('tools') == tools
    assert final.get('tool_choice') in ('none', {'type': 'none'})
    results = codec.tool_results([{'id': 'a', 'name': 'search', 'content': 'result'}])
    assert results


def test_responses_parallel_call_deltas_assemble_correct_ids():
    codec = ResponsesCodec()
    assembler = ToolCallAssembler()
    events = [
        {'type': 'response.output_item.added', 'output_index': 1,
         'item': {'type': 'function_call', 'call_id': 'call-a', 'name': 'search'}},
        {'type': 'response.output_item.added', 'output_index': 2,
         'item': {'type': 'function_call', 'call_id': 'call-b', 'name': 'search'}},
        {'type': 'response.function_call_arguments.delta', 'output_index': 1, 'delta': '{"query":"a"}'},
        {'type': 'response.function_call_arguments.delta', 'output_index': 2, 'delta': '{"query":"b"}'},
        {'type': 'response.output_item.done', 'output_index': 2,
         'item': {'type': 'function_call', 'call_id': 'call-b', 'name': 'search', 'arguments': '{"query":"b"}'}},
        {'type': 'response.output_item.done', 'output_index': 1,
         'item': {'type': 'function_call', 'call_id': 'call-a', 'name': 'search', 'arguments': '{"query":"a"}'}},
    ]
    observed = []
    for entry in events:
        observed.extend(assembler.accept(codec.parse_event(entry)))
    done = [event.data for event in observed if event.type == 'ToolCallDone']
    assert done == [{'id': 'call-b', 'name': 'search', 'arguments': {'query': 'b'}},
                    {'id': 'call-a', 'name': 'search', 'arguments': {'query': 'a'}}]


def test_chat_partial_tool_args_assembler_handles_fragments():
    codec = ChatCompletionsCodec()
    assembler = ToolCallAssembler()
    chunks = [
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'id': 'id-1', 'function': {'name': 'search', 'arguments': '{"q"'}}]}, 'finish_reason': None}]},
        {'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': ':"a"}'}}]}, 'finish_reason': None}]},
        {'choices': [{'delta': {}, 'finish_reason': 'tool_calls'}]},
    ]
    observed = []
    for chunk in chunks:
        observed.extend(assembler.accept(codec.parse_event(chunk)))
    assert [event.data for event in observed if event.type == 'ToolCallDone'] == [
        {'id': 'id-1', 'name': 'search', 'arguments': {'q': 'a'}}]
