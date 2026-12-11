"""Strict local HTTP E2E for all three codecs, using the *real* OpenAI SDK.

These tests intentionally do NOT inject run_turn(stream_transport=...). Real
OpenAI SDK HTTP serialization (including Responses.stream) reaches a strict
ASGI server on 127.0.0.1; Anthropic uses the production pinned httpx path.
"""
from __future__ import annotations

import asyncio
import socket
import threading
import time

import pytest
import uvicorn

import strict_sdk_server as cc_server
import responses_sdk_server as resp_server


def _port() -> int:
    # Cross-worker safe allocation: a bare bind(0) can hand the same ephemeral
    # port to two xdist workers, and a saturated range raises EADDRINUSE.
    from port_alloc import allocate_port
    return allocate_port()


def _serve(app):
    port = _port()
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port,
                                          log_level='error', access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            return port, server, thread
        time.sleep(.05)
    raise RuntimeError('strict local HTTP server did not start')


@pytest.fixture(scope='module')
def strict_http():
    port, server, thread = _serve(cc_server.app)
    cc_server.PORT = port
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=7)


@pytest.mark.asyncio
@pytest.mark.parametrize('protocol,model,mode,rounds', [
    ('chat_completions', 'my-relay-model', 'ok', 30),
    ('chat_completions', 'deepseek-chat', 'deepseek', 30),
    ('chat_completions', 'gpt-4o', 'gpt4o', 30),
    ('chat_completions', 'some-relay-model', 'notools', 30),
    ('chat_completions', 'o-relay-x', 'notemp', 30),
    ('messages', 'claude-sonnet-4-6', 'anth_ok', 30),
    ('messages', 'claude-sonnet-4-20250514', 'sonnet4', 30),
    ('chat_completions', 'my-relay-model', 'loop', 30),
    ('messages', 'claude-sonnet-4-6', 'loop', 3),
])
async def test_real_sdk_strict_tool_loop_and_vendor_limits(strict_http, protocol, model, mode, rounds):
    # Each provider actually opens a socket, sends the real SDK wire request,
    # parses incremental events, and replays tool history on follow-up.
    path = '' if protocol == 'messages' else 'v1'
    outcome = await cc_server.drive(
        f'strict {protocol} {mode}', protocol, model, mode,
        max_rounds=rounds, path=path)
    assert outcome['error'] is None, outcome
    assert outcome['text']
    requests = outcome['calls']
    assert requests
    if mode == 'loop':
        assert len(requests) == rounds + 1
        assert outcome['events'].count('tool_call_finished') == rounds
        assert requests[-1]['tool_choice'] == (
            {'type': 'none'} if protocol == 'messages' else 'none')
    elif mode == 'notools':
        assert len(requests) == 2
        assert requests[0]['tools'] is True
        assert requests[-1]['tools'] is False
        assert 'tool_fallback_notice' in outcome['events']
    else:
        assert outcome['events'].count('tool_call_finished') == 1
        assert len(requests) >= 2
    if mode == 'deepseek':
        assert requests[-1]['max_tokens'] <= 8192
    if mode == 'gpt4o':
        assert requests[-1]['max_tokens'] <= 16384
    if mode == 'sonnet4':
        assert requests[-1]['max_tokens'] <= 64000
    if mode == 'notemp':
        # Explicit 400 fallback is remembered for the next request.
        assert len(requests) >= 3
        assert requests[-1]['temperature'] is None


@pytest.fixture
def responses_http():
    port, server, thread = _serve(resp_server.app)
    resp_server.LOG.clear()
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(timeout=7)


@pytest.mark.asyncio
async def test_real_openai_responses_sdk_replays_encrypted_reasoning(responses_http):
    outcome = await resp_server.main(responses_http)
    assert outcome is not None
    assert outcome['error'] is None, outcome
    assert outcome['text'] == 'RESP-ANSWER'
    assert outcome['events'].count('tool_call_finished') == 1
    assert len(outcome['requests']) == 2
    first, second = outcome['requests']
    assert first['store'] is False
    assert 'reasoning.encrypted_content' in first['include']
    items = second['input']
    reasoning = next(i for i, item in enumerate(items) if item.get('type') == 'reasoning')
    function_call = next(i for i, item in enumerate(items) if item.get('type') == 'function_call')
    function_result = next(i for i, item in enumerate(items)
                           if item.get('type') == 'function_call_output')
    assert reasoning < function_call < function_result
    assert items[reasoning]['encrypted_content'] == 'enc-1'
    assert items[function_result]['call_id'] == items[function_call]['call_id']


@pytest.mark.asyncio
async def test_real_sdk_run_turn_ignores_vendor_events_before_response_created(responses_http, monkeypatch):
    """Reproduce the actual chat path: run_turn -> ResponsesCodec -> real SDK HTTP."""
    monkeypatch.setattr(resp_server, 'INJECT_VENDOR_EVENT_BEFORE_CREATED', True)
    outcome = await resp_server.main(responses_http)
    assert outcome is not None
    assert outcome['error'] is None, outcome
    assert outcome['text'] == 'RESP-ANSWER'
    assert outcome['events'].count('tool_call_finished') == 1
    assert len(outcome['requests']) == 2
