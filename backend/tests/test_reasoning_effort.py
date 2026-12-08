"""Thinking-strength contract and end-to-end propagation without network calls."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.protocol_adapters import ChatCompletionsAdapter, MessagesAdapter, ResponsesAdapter
from app.ai.gemini_provider import GeminiProvider
from app.ai.request_params import _UNSUPPORTED
from app.ai.turn_runtime import run_turn
from app.routers.chat import ChatRequest, _stream_chat_with_context_retry
from app.routers.execution_resume import ResumeBody


@pytest.fixture(autouse=True)
def clean_parameter_cache():
    _UNSUPPORTED.clear()
    yield
    _UNSUPPORTED.clear()


@pytest.mark.parametrize("level", [None, "low", "medium", "high", "xhigh", "max"])
def test_chat_and_resume_contract(level):
    assert ChatRequest(message="hi", reasoning_effort=level).reasoning_effort == level
    assert ResumeBody(conversation_id=1, confirm_new_model_call=True,
                      reasoning_effort=level).reasoning_effort == level
    assert ChatRequest(message="hi").reasoning_effort is None


@pytest.mark.parametrize("invalid", ["ultra", "", "none", 1, [], {}])
def test_chat_request_rejects_invalid_effort(invalid):
    with pytest.raises(ValidationError):
        ChatRequest(message="hi", reasoning_effort=invalid)
    with pytest.raises(ValidationError):
        ResumeBody(conversation_id=1, confirm_new_model_call=True,
                   reasoning_effort=invalid)


@pytest.mark.asyncio
async def test_router_stream_passes_explicit_effort_and_keeps_legacy_none_signature():
    seen = []

    async def modern(*, messages, system_prompt, temperature, reasoning_effort):
        seen.append(reasoning_effort)
        yield "ok"

    async def legacy(*, messages, system_prompt, temperature):
        yield "legacy"

    assert [x async for x in _stream_chat_with_context_retry(
        modern, None, [], "", .7, reasoning_effort="max")] == ["ok"]
    assert seen == ["max"]
    assert [x async for x in _stream_chat_with_context_retry(
        legacy, None, [], "", .7)] == ["legacy"]


@pytest.mark.asyncio
@pytest.mark.parametrize("level", ["xhigh", "max"])
@pytest.mark.parametrize("codec,model,field,expected", [
    (ChatCompletionsCodec(), "gpt-5", "reasoning_effort", "high"),
    (ResponsesCodec(), "gpt-5", "reasoning", {"effort": "high"}),
    (MessagesCodec(), "claude-sonnet-4", "thinking", {"type": "enabled", "budget_tokens": 24576}),
])
async def test_run_turn_and_codecs_propagate_effort(codec, model, field, expected, level):
    provider = SimpleNamespace(codec=codec, model=model,
                               model_profile=resolve_profile("", model), base_url="")
    bodies = []

    async def transport(provider, codec, body):
        bodies.append(body)
        yield NormalizedEvent("TextDelta", {"text": "answer"})
        yield NormalizedEvent("Stop", {"reason": "end"})

    async def execute(name, args):
        raise AssertionError("No tools requested")

    chunks = [x async for x in run_turn(
        provider=provider, messages=[{"role": "user", "content": "hi"}],
        system_prompt="", user_id=1, execute=execute, enabled_tools={},
        stream_transport=transport, reasoning_effort=level)]
    assert "answer" in chunks
    if field == "thinking" and level == "xhigh":
        expected = {"type": "enabled", "budget_tokens": 18432}
    assert bodies[0][field] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("codec,model,field", [
    (ChatCompletionsCodec(), "gpt-5", "reasoning_effort"),
    (ResponsesCodec(), "gpt-5", "reasoning"),
    (MessagesCodec(), "claude-sonnet-4", "thinking"),
])
async def test_run_turn_drops_rejected_reasoning_once(codec, model, field):
    provider = SimpleNamespace(codec=codec, model=model,
                               model_profile=resolve_profile("", model), base_url="")
    bodies = []

    async def transport(provider, codec, body):
        bodies.append(body)
        if len(bodies) == 1:
            request = httpx.Request("POST", "https://relay.example")
            response = httpx.Response(400, request=request, json={
                "error": {"message": f"Unsupported parameter: {field}"}})
            raise httpx.HTTPStatusError("bad request", request=request, response=response)
        yield NormalizedEvent("TextDelta", {"text": "answer"})
        yield NormalizedEvent("Stop", {"reason": "end"})

    async def execute(name, args):
        raise AssertionError("No tools requested")

    chunks = [x async for x in run_turn(
        provider=provider, messages=[{"role": "user", "content": "hi"}],
        system_prompt="", user_id=1, execute=execute, enabled_tools={},
        stream_transport=transport, reasoning_effort="max")]
    assert "answer" in chunks
    assert len(bodies) == 2
    assert field in bodies[0]
    assert field not in bodies[1]


@pytest.mark.asyncio
async def test_responses_codec_drops_unsupported_reasoning_before_events():
    codec = ResponsesCodec()
    calls = []

    async def events():
        yield {"type": "response.output_text.delta", "delta": "ok"}
        yield {"type": "response.completed", "response": {}}

    async def create(**body):
        calls.append(body)
        if len(calls) == 1:
            request = httpx.Request("POST", "https://relay.example")
            response = httpx.Response(400, request=request, json={
                "error": {"message": "Unsupported parameter: reasoning"}})
            raise httpx.HTTPStatusError("bad request", request=request, response=response)
        return events()

    body = codec.build_request(
        model="gpt-5", messages=[], tools=[], profile=resolve_profile("", "gpt-5"),
        reasoning_effort="low")
    client = SimpleNamespace(responses=SimpleNamespace(create=create), base_url="")
    result = [event async for event in codec.stream(client, body)]
    assert [event.data["text"] for event in result if event.type == "TextDelta"] == ["ok"]
    assert len(calls) == 2
    assert "reasoning" not in calls[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [False, True])
async def test_chat_completions_provider_direct_and_auto_search_effort(auto):
    provider = ChatCompletionsAdapter(api_key="test", model="gpt-5", base_url="https://relay.example")

    async def events():
        yield {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}

    create = AsyncMock(side_effect=lambda **kwargs: events())
    provider.client.chat.completions.create = create
    method = provider.chat_stream_auto_web_search if auto else provider.chat_stream
    try:
        assert [x async for x in method(
            [{"role": "user", "content": "hi"}], reasoning_effort="max")] == ["ok"]
        assert create.call_args.kwargs["reasoning_effort"] == "high"
    finally:
        await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [False, True])
async def test_responses_provider_direct_and_auto_search_effort(auto):
    provider = ResponsesAdapter(api_key="test", model="gpt-5", base_url="https://relay.example")

    class Events:
        def __aiter__(self):
            async def stream():
                yield SimpleNamespace(type="response.output_text.delta", delta="ok")
            return stream()

        async def close(self):
            pass

    create = AsyncMock(side_effect=lambda **kwargs: Events())
    provider.client.responses.create = create
    method = provider.chat_stream_auto_web_search if auto else provider.chat_stream
    try:
        assert [x async for x in method(
            [{"role": "user", "content": "hi"}], reasoning_effort="max")] == ["ok"]
        assert create.call_args.kwargs["reasoning"] == {"effort": "high"}
    finally:
        await provider.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("auto", [False, True])
async def test_messages_provider_direct_and_auto_search_effort(auto):
    import json
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text='data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"ok"}}\n\n')

    provider = MessagesAdapter(api_key="test", model="claude-sonnet-4", max_output_tokens=8192)
    provider._http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    method = provider.chat_stream_auto_web_search if auto else provider.chat_stream
    assert [x async for x in method(
        [{"role": "user", "content": "hi"}], reasoning_effort="max")] == ["ok"]
    assert bodies[0]["thinking"] == {"type": "enabled", "budget_tokens": 7168}
    assert "temperature" not in bodies[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("level,budget", [("medium", 4096), ("xhigh", 12288)])
async def test_gemini_direct_stream_effort(level, budget):
    provider = GeminiProvider(api_key="test", model="gemini-2.5-pro")

    async def events():
        yield SimpleNamespace(text="ok", candidates=[])

    create = AsyncMock(side_effect=lambda **kwargs: events())
    provider.client.aio.models.generate_content_stream = create
    try:
        assert [x async for x in provider.chat_stream(
            [{"role": "user", "content": "hi"}], reasoning_effort=level)] == ["ok"]
        assert create.call_args.kwargs["config"].thinking_config.thinking_budget == budget
    finally:
        await provider.aclose()


@pytest.mark.asyncio
async def test_reasoning_rejections_can_be_persisted(tmp_path):
    import json
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.ai.model_capability_store import remember_unsupported_parameter
    from app.models.ai_model_capability import AIModelCapability
    from app.ai.request_params import request_parameters, seed_parameter_compatibility

    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "effort.sqlite"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda connection: AIModelCapability.__table__.create(connection))
        async with async_sessionmaker(engine)() as db:
            for parameter in ("reasoning_effort", "reasoning", "thinking", "thinking_config"):
                await remember_unsupported_parameter(db, "", "gpt-5", parameter)
            await db.commit()
        async with async_sessionmaker(engine)() as db:
            row = await db.get(AIModelCapability, (resolve_profile("", "gpt-5").base_url_hash, "gpt-5"))
            rejected = json.loads(row.unsupported_parameters)
            seed_parameter_compatibility("responses", "gpt-5", "", rejected)
            assert "reasoning" not in request_parameters(
                "responses", "gpt-5", .7, 8192, reasoning_effort="high")
    finally:
        await engine.dispose()
