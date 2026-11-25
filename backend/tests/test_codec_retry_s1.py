"""S1 adversarial relay fixtures for optional parameters and maximum output."""
import json
from types import SimpleNamespace
import pytest
import httpx
from app.ai.codecs import ResponsesCodec
from app.ai.model_profile import resolve_profile
from app.ai.request_params import request_with_parameter_retry


def upstream_400(message):
    request = httpx.Request('POST', 'https://relay.example/v1/responses')
    response = httpx.Response(400, json={'error': {'message': message}}, request=request)
    return httpx.HTTPStatusError(message, request=request, response=response)


@pytest.mark.asyncio
async def test_output_ceiling_is_learned_and_retried_once():
    calls = []
    observed = []
    async def send(params):
        calls.append(params.copy())
        if len(calls) == 1:
            raise upstream_400('max_output_tokens limit 8192')
        return 'ok'
    async def observer(exc, params):
        observed.append((str(exc), dict(params)))
    result = await request_with_parameter_retry('responses', 'relay', 'https://relay.example',
                                                0.2, 16000, send, on_error=observer)
    assert result == 'ok'
    assert [c['max_output_tokens'] for c in calls] == [16000, 8192]
    assert len(observed) == 1


class FakeStream:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True

    def __aiter__(self):
        async def iterator():
            yield {'type': 'response.output_text.delta', 'delta': 'hello'}
            yield {'type': 'response.completed', 'response': {'usage': {'input_tokens': 12, 'output_tokens': 1}}}
        return iterator()


class FakeResponses:
    def __init__(self):
        self.calls = []
        self.streams = []

    async def create(self, **body):
        self.calls.append(dict(body))
        if 'include' in body:
            raise upstream_400('unsupported include parameter')
        if 'store' in body:
            raise upstream_400('store parameter is not supported')
        result = FakeStream()
        self.streams.append(result)
        return result


@pytest.mark.asyncio
async def test_responses_retries_include_then_store_before_text_and_notifies_observer():
    codec = ResponsesCodec()
    relay = FakeResponses()
    observed = []
    async def observer(exc, params):
        observed.append(str(exc))
    codec.on_error = observer
    body = codec.build_request(model='relay', messages=[{'role': 'user', 'content': 'hi'}],
                               tools=[], profile=resolve_profile('', 'relay'))
    events = [event async for event in codec.stream(SimpleNamespace(responses=relay), body)]
    assert len(relay.calls) == 3
    assert len(observed) == 2
    assert [event.data['text'] for event in events if event.type == 'TextDelta'] == ['hello']
    assert events[-1].type == 'Stop'
