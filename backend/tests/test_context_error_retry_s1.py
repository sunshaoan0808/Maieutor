import pytest
import httpx
from types import SimpleNamespace
from app.routers.chat import _stream_chat_with_context_retry
from app.ai.model_profile import resolve_profile


def fail_context():
    request = httpx.Request('POST','https://relay.example/v1/messages')
    response = httpx.Response(400,request=request,json={'error': {'message': 'context length maximum 8192'}})
    return httpx.HTTPStatusError('context too long',request=request,response=response)


@pytest.mark.asyncio
async def test_context_failure_retries_once_with_shorter_contiguous_history():
    history = [{'role': 'user', 'content': 'earlier ' * 9000},
               {'role': 'assistant', 'content': 'older response'},
               {'role': 'user', 'content': 'latest'}]
    seen = []
    provider = SimpleNamespace(model_profile=resolve_profile('', 'relay'), model='relay',
                               base_url='', max_context_tokens=258000, max_output_tokens=128000)
    async def stream_method(*,messages,system_prompt,temperature):
        seen.append(messages)
        if len(seen) == 1:
            raise fail_context()
        yield 'answer'
    result = [c async for c in _stream_chat_with_context_retry(stream_method,provider,history,'rules',0.7)]
    assert result == ['answer']
    assert len(seen) == 2
    assert seen[1] == [history[-1]]
    assert provider.max_context_tokens == 8192
    assert provider.max_output_tokens <= 8192


@pytest.mark.asyncio
async def test_context_failure_after_first_token_does_not_retry():
    seen=[]
    provider = SimpleNamespace(model_profile=resolve_profile('', 'relay'), model='relay',
                               base_url='', max_context_tokens=258000, max_output_tokens=128000)
    async def stream_method(*, messages, system_prompt, temperature):
        seen.append(1)
        yield 'partial'
        raise fail_context()
    pieces=[]
    with pytest.raises(httpx.HTTPStatusError):
        async for item in _stream_chat_with_context_retry(
                stream_method,provider,[{'role':'user','content':'hi'}],'rules',0.7):
            pieces.append(item)
    assert pieces == ['partial']
    assert len(seen) == 1
