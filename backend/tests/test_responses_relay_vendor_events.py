"""A compatible relay may put vendor metadata ahead of Responses events."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.ai.protocol_adapters import ResponsesAdapter


class FakeStream:
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __aiter__(self):
        async def iterate():
            for event in self.events:
                yield event
        return iterate()

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_relay_rate_limits_before_created_does_not_break_chat():
    provider = ResponsesAdapter(api_key="test", model="deepseek-v4.1-flash", base_url="https://relay.example/v1")
    stream = FakeStream([
        SimpleNamespace(type="codex.rate_limits"),
        SimpleNamespace(type="response.created"),
        SimpleNamespace(type="response.output_text.delta", delta="你好"),
        SimpleNamespace(type="response.completed", response=SimpleNamespace(status="completed")),
    ])
    provider.client.responses.create = AsyncMock(return_value=stream)
    output = [part async for part in provider.chat_stream([{"role": "user", "content": "hi"}])]
    assert "".join(output) == "你好"
    provider.client.responses.create.assert_awaited_once()
    assert provider.client.responses.create.await_args.kwargs["stream"] is True
    assert stream.closed


@pytest.mark.asyncio
async def test_relay_vendor_events_do_not_mask_empty_stream():
    provider = ResponsesAdapter(api_key="test", model="deepseek-v4.1-flash", base_url="https://relay.example/v1")
    stream = FakeStream([SimpleNamespace(type="codex.rate_limits")])
    provider.client.responses.create = AsyncMock(return_value=stream)
    output = [part async for part in provider.chat_stream([{"role": "user", "content": "hi"}])]
    assert not output
    assert stream.closed
