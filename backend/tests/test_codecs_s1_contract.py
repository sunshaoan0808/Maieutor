"""Strict, deterministic request/replay contracts for all three wire protocols."""
import pytest
from app.ai.codecs import ChatCompletionsCodec, ResponsesCodec, MessagesCodec
from app.ai.codecs.base import AssistantTurn
from app.ai.model_profile import resolve_profile


TOOLS = [{'type': 'function', 'function': {'name': 'search', 'parameters': {'type': 'object'}}}]
CLAUDE_TOOLS = [{'name': 'search', 'input_schema': {'type': 'object'}}]


@pytest.mark.parametrize('codec,tools', [
    (ChatCompletionsCodec(), TOOLS), (ResponsesCodec(), TOOLS), (MessagesCodec(), CLAUDE_TOOLS),
])
def test_forced_final_has_tools_and_output_fits_window(codec, tools):
    profile = resolve_profile('https://relay.invalid', 'some-relay', learned={'context_window': 8_000, 'max_output': 8_000})
    history = [{'role': 'user', 'content': 'search please'}]
    body = codec.build_request(model='some-relay', messages=history, tools=tools, profile=profile,
                               tool_choice='none', input_tokens=6_000, tool_tokens=100)
    assert body['tools'] == tools
    assert (body['tool_choice'] == {'type': 'none'} if isinstance(codec, MessagesCodec)
            else body['tool_choice'] == 'none')
    assert body.get('max_output_tokens', body.get('max_tokens')) <= 8_000 - 6_000 - 100


def test_messages_parallel_results_first_in_single_user_message_and_thinking_replay():
    codec = MessagesCodec()
    turn = AssistantTurn(protocol='messages', model='relay', raw=[
        {'type': 'thinking', 'thinking': 'original', 'signature': 'opaque-sig'},
        {'type': 'redacted_thinking', 'data': 'redacted'},
        {'type': 'tool_use', 'id': 'a', 'name': 'search', 'input': {'query': 'first'}},
        {'type': 'tool_use', 'id': 'b', 'name': 'search', 'input': {'query': 'second'}},
    ])
    assistant = codec.replay_assistant(turn, model='relay')
    assert [block['type'] for block in assistant[0]['content']] == ['thinking', 'redacted_thinking', 'tool_use', 'tool_use']
    assert assistant[0]['content'][0]['signature'] == 'opaque-sig'
    assert codec.replay_assistant(turn, model='different') == []
    results = codec.tool_results([{'id': 'a', 'name': 'search', 'content': 'one'}, {'id': 'b', 'name': 'search', 'content': 'two'}])
    assert len(results) == 1
    assert [item['tool_use_id'] for item in results[0]['content']] == ['a', 'b']
    body = codec.build_request(model='relay', messages=[{'role': 'user', 'content': 'a'}, *assistant, *results],
                               tools=CLAUDE_TOOLS, profile=resolve_profile('', 'relay'), tool_choice='none')
    assert body['tools'] == CLAUDE_TOOLS
    with pytest.raises(ValueError, match='tools required'):
        codec.build_request(model='relay', messages=body['messages'], tools=[], profile=resolve_profile('', 'relay'))


def test_responses_replay_reasoning_and_call_ids():
    codec = ResponsesCodec()
    turn = AssistantTurn(protocol='responses', model='gpt-5', raw=[
        {'type': 'reasoning', 'id': 'rs-1', 'encrypted_content': 'keep'},
        {'type': 'function_call', 'name': 'search', 'call_id': 'call-1', 'arguments': '{}'},
    ])
    assert codec.replay_assistant(turn, model='gpt-5') == turn.raw
    assert codec.replay_assistant(turn, model='gpt-6') == []
    assert codec.tool_results([{'id': 'call-1', 'name': 'search', 'content': 'done'}])[0]['call_id'] == 'call-1'
    body = codec.build_request(model='gpt-5', messages=turn.raw, tools=TOOLS, profile=resolve_profile('', 'gpt-5'))
    assert body['store'] is False
    assert body['include'] == ['reasoning.encrypted_content']
    assert 'include' not in codec.build_request(model='gpt-5', messages=[], tools=TOOLS,
                           profile=resolve_profile('', 'gpt-5'), supported_optional={'store'})


def test_chat_completions_allows_null_content_and_call_id_matches():
    codec = ChatCompletionsCodec()
    turn = AssistantTurn(protocol='chat_completions', model='relay', tool_calls=[
        {'id': 'call-1', 'type': 'function', 'function': {'name': 'search', 'arguments': '{}'}}])
    assistant = codec.replay_assistant(turn, model='relay')
    assert assistant[0]['content'] is None
    assert assistant[0]['tool_calls'][0]['id'] == 'call-1'
    assert codec.tool_results([{'id': 'call-1', 'name': 'search', 'content': '{}'}])[0]['tool_call_id'] == 'call-1'
    assert codec.parse_event({'choices': [{'delta': {'tool_calls': [{'index': 0, 'function': {'arguments': '{'}}]}, 'finish_reason': None}]})[0].type == 'ToolCallArgsDelta'


def test_messages_cache_breakpoints_are_copy_on_write_and_preserve_signed_thinking():
    codec = MessagesCodec()
    original = [{'role': 'user', 'content': [{'type': 'text', 'text': 'hi'}]},
                {'role': 'assistant', 'content': [
                    {'type': 'thinking', 'thinking': 'secret', 'signature': 'sig'},
                    {'type': 'tool_use', 'id': '1', 'name': 'search', 'input': {}}]}]
    profile = resolve_profile('', 'claude-sonnet-5')
    wire = codec.build_request(model='claude-sonnet-5', messages=original,
                               tools=CLAUDE_TOOLS, profile=profile, system_prompt='Coach')
    assert wire['messages'][0]['content'][0]['cache_control'] == {'type': 'ephemeral'}
    assert 'cache_control' not in original[0]['content'][0]
    assert wire['messages'][1]['content'][0] == original[1]['content'][0]
    assert wire['system'][0]['cache_control'] == {'type': 'ephemeral'}
