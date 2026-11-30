import json
from types import SimpleNamespace

import pytest

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.protocols import CHAT_COMPLETIONS, MESSAGES, RESPONSES
from app.ai.turn_runtime import run_turn
from app.services.agent_execution_stream import execution_event_stream
from app.services.tool_registry import COACH_READ_TOOLS
from app.services.turn_steering import (
    drain_turn_steers,
    mark_turn_phase,
    register_active_turn,
    try_steer_active_turn,
    unregister_active_turn,
)


def fake_provider(codec):
    return SimpleNamespace(
        codec=codec,
        model='fake-model',
        model_profile=resolve_profile('', 'fake-model'),
        record_last_usage=lambda **kwargs: None,
    )


def test_steering_registry_owner_scope_and_phase_rules():
    turn_id = '11111111-1111-1111-1111-111111111111'
    register_active_turn(turn_id, user_id=7, conversation_id=99, supports_mid_loop=True)
    try:
        # Foreign user or mismatched conversation cannot steer
        assert try_steer_active_turn(turn_id, user_id=8, message='hi', conversation_id=99)['accepted'] is False
        assert try_steer_active_turn(turn_id, user_id=7, message='hi', conversation_id=100)['accepted'] is False

        # Owner in tool_loop phase is accepted
        res = try_steer_active_turn(turn_id, user_id=7, message='别讲原理，直接给步骤', conversation_id=99)
        assert res == {'accepted': True, 'mode': 'mid_loop', 'pending_count': 1}
        assert drain_turn_steers(turn_id) == ['别讲原理，直接给步骤']
        assert drain_turn_steers(turn_id) == []

        # Once model enters streaming_text, steering falls back to soft_interrupt
        mark_turn_phase(turn_id, 'streaming_text')
        res2 = try_steer_active_turn(turn_id, user_id=7, message='换个例子', conversation_id=99)
        assert res2 == {'accepted': False, 'mode': 'soft_interrupt', 'reason': 'streaming_text'}
    finally:
        unregister_active_turn(turn_id)

    assert try_steer_active_turn(turn_id, user_id=7, message='after close')['accepted'] is False


@pytest.mark.asyncio
@pytest.mark.parametrize('protocol', [CHAT_COMPLETIONS, RESPONSES, MESSAGES])
async def test_mid_loop_steer_injects_cleanly_across_all_wire_protocols(protocol):
    turn_id = f'steer-proto-{protocol}'
    register_active_turn(turn_id, user_id=13, conversation_id=42, supports_mid_loop=True)
    seen_bodies = []
    emitted_events = []
    records = []

    codec = {
        CHAT_COMPLETIONS: ChatCompletionsCodec(),
        RESPONSES: ResponsesCodec(),
        MESSAGES: MessagesCodec(),
    }[protocol]

    async def transport(provider, _codec, body):
        seen_bodies.append(body)
        if len(seen_bodies) == 1:
            yield NormalizedEvent(
                'ToolCallDone',
                {'id': 'call-1', 'name': 'search_notes', 'arguments': {'query': '梯度下降'}},
            )
            yield NormalizedEvent('Stop', {'reason': 'tool_use'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '好的，直接给你 3 个落地步骤。'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def executor(name, args):
        # User submits steering correction while the tool is running!
        res = try_steer_active_turn(
            turn_id,
            user_id=13,
            conversation_id=42,
            message='不用讲数学推导，直接给落地步骤',
        )
        assert res['accepted'] is True
        return {'results': [{'id': 1, 'title': '梯度下降笔记'}]}

    try:
        async for chunk in run_turn(
            provider=fake_provider(codec),
            messages=[{'role': 'user', 'content': '帮我讲讲梯度下降'}],
            system_prompt='system',
            user_id=13,
            execute=executor,
            enabled_tools={'search_notes': COACH_READ_TOOLS['search_notes']},
            stream_transport=transport,
            records=records,
            on_phase_change=lambda p: mark_turn_phase(turn_id, p),
            drain_steers=lambda: drain_turn_steers(turn_id),
        ):
            emitted_events.append(chunk)
    finally:
        unregister_active_turn(turn_id)

    assert len(seen_bodies) == 2
    second_body = seen_bodies[1]
    wire_items = second_body.get('input') if protocol == RESPONSES else second_body.get('messages')
    serialized = json.dumps(wire_items, ensure_ascii=False)
    assert '不用讲数学推导，直接给落地步骤' in serialized

    if protocol == MESSAGES:
        # Anthropic Messages API strictly forbids consecutive user messages.
        roles = [msg.get('role') for msg in wire_items]
        for prev, curr in zip(roles, roles[1:]):
            assert not (prev == 'user' and curr == 'user'), f'Invalid consecutive user roles: {roles}'

    steer_events = [e for e in emitted_events if isinstance(e, dict) and e.get('type') == 'steer_applied']
    assert len(steer_events) == 1
    assert '不用讲数学推导' in steer_events[0]['message']
    assert any(r['tool_name'] == 'user_steer' for r in records)


@pytest.mark.asyncio
async def test_steer_queued_before_non_tool_round_finishes_is_never_dropped():
    turn_id = 'steer-race-no-tools'
    register_active_turn(turn_id, user_id=5, conversation_id=10, supports_mid_loop=True)
    rounds = 0
    seen_texts = []

    async def transport(provider, _codec, body):
        nonlocal rounds
        rounds += 1
        if rounds == 1:
            # Steer arrives right before short reply ends (still in tool_loop phase)
            res = try_steer_active_turn(turn_id, user_id=5, conversation_id=10, message='改成表格输出')
            assert res['accepted'] is True
            yield NormalizedEvent('TextDelta', {'text': '初版回复'})
            yield NormalizedEvent('Stop', {'reason': 'end'})
        else:
            yield NormalizedEvent('TextDelta', {'text': '| 项目 | 说明 |'})
            yield NormalizedEvent('Stop', {'reason': 'end'})

    async def executor(name, args):
        return {}

    try:
        async for chunk in run_turn(
            provider=fake_provider(ChatCompletionsCodec()),
            messages=[{'role': 'user', 'content': '总结一下'}],
            system_prompt='system',
            user_id=5,
            execute=executor,
            enabled_tools={'search_notes': COACH_READ_TOOLS['search_notes']},
            stream_transport=transport,
            on_phase_change=lambda p: mark_turn_phase(turn_id, p),
            drain_steers=lambda: drain_turn_steers(turn_id),
        ):
            if isinstance(chunk, str):
                seen_texts.append(chunk)
    finally:
        unregister_active_turn(turn_id)

    assert rounds == 2
    assert '| 项目 | 说明 |' in ''.join(seen_texts)


@pytest.mark.asyncio
async def test_execution_stream_emits_steer_applied_without_leaking_text_to_metadata_journal():
    journaled = []

    async def raw_source():
        yield 'data: ' + json.dumps({'type': 'steer_applied', 'message': '私有纠偏文本', 'round': 1}, ensure_ascii=False) + '\n\n'
        yield 'data: [DONE]\n\n'

    async def record_meta(event: dict):
        journaled.append(event)

    frames = []
    async for frame in execution_event_stream(raw_source(), 'run-steer-1', on_metadata_event=record_meta):
        frames.append(frame)

    sse_steer = [json.loads(f[6:]) for f in frames if f.startswith('data: {') and 'steer_applied' in f]
    assert len(sse_steer) == 1
    assert sse_steer[0]['message'] == '私有纠偏文本'

    journal_steer = [e for e in journaled if e.get('type') == 'steer_applied']
    assert len(journal_steer) == 1
    assert 'message' not in journal_steer[0]
