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


def test_gpt6_and_all_codecs_stream_live_thinking_deltas():
    from app.ai.codecs.gemini import GeminiCodec
    from app.ai.request_params import default_output_tokens, is_thinking_model

    for model in ('gpt-6.2-sol', 'gpt-6.2', 'gpt-6-luna'):
        assert is_thinking_model(model) is True, model
        assert default_output_tokens(model, None) == 16000, model

    resp_codec = ResponsesCodec()
    body = resp_codec.build_request(
        model='gpt-6.2-sol',
        messages=[{'role': 'user', 'content': 'hi'}],
        tools=TOOLS,
        profile=resolve_profile('', 'gpt-6.2-sol'),
        reasoning_effort='medium',
    )
    assert body['reasoning'] == {'effort': 'medium', 'summary': 'auto'}
    body_default = resp_codec.build_request(
        model='gpt-6.2-sol',
        messages=[{'role': 'user', 'content': 'hi'}],
        tools=TOOLS,
        profile=resolve_profile('', 'gpt-6.2-sol'),
    )
    assert body_default['reasoning'] == {'summary': 'auto'}

    assert resp_codec.parse_event({
        'type': 'response.reasoning_summary_text.delta',
        'delta': '先查目录再拆分十章',
    })[0].type == 'ThinkingDelta'
    assert resp_codec.parse_event({
        'type': 'response.reasoning_text.delta',
        'delta': '逐章核对核心概念',
    })[0].data == {'text': '逐章核对核心概念'}
    assert resp_codec.parse_event({
        'type': 'response.reasoning_summary_part.done',
    })[0].data == {'text': '\n\n'}

    chat_codec = ChatCompletionsCodec()
    alt = chat_codec.parse_event({
        'choices': [{'delta': {'reasoning': '正在思考解法'}, 'finish_reason': None}],
    })
    assert len(alt) == 1 and alt[0].type == 'ThinkingDelta' and alt[0].data == {'text': '正在思考解法'}

    gem_codec = GeminiCodec()
    gem_events = gem_codec.parse_event({
        'candidates': [{
            'index': 0,
            'content': {'role': 'model', 'parts': [{'text': '先拆解前提', 'thought': True}]},
        }],
    })
    assert any(ev.type == 'ThinkingDelta' and ev.data == {'text': '先拆解前提'} for ev in gem_events)


@pytest.mark.asyncio
async def test_responses_summary_fallback_and_turn_runtime_streaming_progress_and_heartbeat():
    import asyncio
    from types import SimpleNamespace
    import httpx
    from app.ai.codecs.base import NormalizedEvent
    from app.ai.tool_compat import _PARAM_UNSUPPORTED
    from app.ai.turn_runtime import run_turn

    _PARAM_UNSUPPORTED.clear()
    try:
        # 1) ResponsesCodec.stream strips only `summary` on 400 and caches rejection
        codec = ResponsesCodec()
        seen_bodies = []

        async def _fake_stream():
            yield {'type': 'response.output_text.delta', 'delta': 'ok'}
            yield {'type': 'response.completed', 'response': {'usage': {'input_tokens': 1, 'output_tokens': 1}}}

        async def _create(**kwargs):
            seen_bodies.append(dict(kwargs))
            if isinstance(kwargs.get('reasoning'), dict) and 'summary' in kwargs['reasoning']:
                req = httpx.Request('POST', 'https://relay.invalid/v1/responses')
                resp = httpx.Response(400, json={'error': {'message': "Unsupported parameter: 'reasoning.summary'"}}, request=req)
                raise httpx.HTTPStatusError('bad request', request=req, response=resp)
            return _fake_stream()

        fake_client = SimpleNamespace(base_url='https://relay.invalid/v1', responses=SimpleNamespace(create=_create))
        body = codec.build_request(
            model='gpt-6.2-sol',
            messages=[{'role': 'user', 'content': 'hi'}],
            tools=[],
            profile=resolve_profile('https://relay.invalid/v1', 'gpt-6.2-sol'),
            base_url='https://relay.invalid/v1',
            reasoning_effort='medium',
        )
        out = [ev async for ev in codec.stream(fake_client, body)]
        assert any(ev.type == 'TextDelta' and ev.data['text'] == 'ok' for ev in out)
        assert seen_bodies[0]['reasoning'] == {'effort': 'medium', 'summary': 'auto'}
        assert seen_bodies[1]['reasoning'] == {'effort': 'medium'}
        next_body = codec.build_request(
            model='gpt-6.2-sol',
            messages=[{'role': 'user', 'content': 'hi'}],
            tools=[],
            profile=resolve_profile('https://relay.invalid/v1', 'gpt-6.2-sol'),
            base_url='https://relay.invalid/v1',
            reasoning_effort='medium',
        )
        assert next_body['reasoning'] == {'effort': 'medium'}
    finally:
        _PARAM_UNSUPPORTED.clear()

    # 2) run_turn emits heartbeat while waiting on slow upstream, emits action_progress
    #    for ToolCallStart, and avoids duplicating Responses reasoning on output_item.done.
    provider = SimpleNamespace(
        codec=ResponsesCodec(),
        model='gpt-6.2-sol',
        base_url='https://relay.invalid/v1',
        model_profile=resolve_profile('https://relay.invalid/v1', 'gpt-6.2-sol'),
        last_response_truncated=False,
    )
    round_idx = 0

    async def fake_transport(_provider, _codec, _body):
        nonlocal round_idx
        round_idx += 1
        if round_idx == 1:
            await asyncio.sleep(0.08)
            yield NormalizedEvent('ThinkingDelta', {'text': '先检索资料'})
            yield NormalizedEvent('Opaque', {'raw': {'type': 'reasoning', 'summary': [{'text': '先检索资料'}]}})
            yield NormalizedEvent('ToolCallStart', {'index': 0, 'id': 'call-1', 'name': 'search_materials'})
            yield NormalizedEvent('ToolCallArgsDelta', {'index': 0, 'fragment': '{"query":"agent"}'})
            yield NormalizedEvent('ToolCallDone', {'id': 'call-1', 'name': 'search_materials', 'arguments': {'query': 'agent'}})
            yield NormalizedEvent('Stop', {'reason': 'tool_use'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '最终整理好的答案'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def fake_execute(name, args):
        return {'results': [{'id': 1, 'title': 'Agent 入门'}]}

    emitted = []
    async for item in run_turn(
        provider=provider,
        messages=[{'role': 'user', 'content': '画导图'}],
        system_prompt='coach',
        user_id=1,
        execute=fake_execute,
        heartbeat_interval=0.05,
        stream_transport=fake_transport,
    ):
        emitted.append(item)

    assert any(isinstance(x, dict) and x.get('type') == 'heartbeat' for x in emitted)
    assert any(isinstance(x, dict) and x.get('type') == 'action_progress' and x.get('tool') == 'search_materials' for x in emitted)
    thinking_chunks = [x['text'] for x in emitted if isinstance(x, dict) and x.get('type') == 'thinking_delta']
    assert thinking_chunks == ['先检索资料']
    assert any(isinstance(x, str) and '最终整理好的答案' in x for x in emitted)
