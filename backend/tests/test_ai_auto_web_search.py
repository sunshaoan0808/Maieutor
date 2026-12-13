"""E batch: model-initiated tool calls, no eager search, SSE events and fallback."""
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import httpx

from app.ai.protocol_adapters import ChatCompletionsAdapter, MessagesAdapter, ResponsesAdapter
from app.ai.tool_compat import _TOOL_UNSUPPORTED
from app.services.web_search import WebSearchResult


def _chat_chunk(*, text=None, tool_calls=None):
    return NS(choices=[NS(delta=NS(content=text, tool_calls=tool_calls or []), finish_reason=None)])


class _Stream:
    def __init__(self, chunks):
        self.chunks = chunks

    def __aiter__(self):
        self.iterator = iter(self.chunks)
        return self

    async def __anext__(self):
        try:
            return next(self.iterator)
        except StopIteration:
            raise StopAsyncIteration


class _ResponsesStream(_Stream):
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def close(self):
        return None


class _ResponsesEndpoint:
    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.requests = []

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        return _ResponsesStream(self.rounds.pop(0))

    async def create(self, **kwargs):
        return self.stream(**kwargs)


class AutoSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_hosted_search_reports_only_completed_provider_sources(self):
        provider = ResponsesAdapter(api_key='test', model='gpt-4o')
        provider.configure_web_search({'coach_web_search_enabled': True}, hosted=True)
        url = 'https://example.org/guide'
        item = NS(type='web_search_call', status='completed', action=NS(
            type='search', sources=[NS(url=url), NS(url='not a web link')]))
        answer = NS(type='response.output_text.delta', delta='See https://example.com/unverified')
        done = NS(type='response.completed', response=NS(output=[item]))
        receipt = NS(type='response.output_item.done', item=item)
        provider.client.responses = _ResponsesEndpoint(
            [receipt, answer, done], [answer, NS(type='response.completed', response=NS(output=[]))], [receipt, answer])
        try:
            chunks = [part async for part in provider.chat_stream_auto_web_search(self.messages)]
            self.assertEqual(chunks[0], answer.delta)
            self.assertEqual(chunks[1]['type'], 'web_search_results')
            self.assertEqual([source['url'] for source in chunks[1]['results']], [url])
            for _ in range(2):
                self.assertEqual([part async for part in provider.chat_stream_auto_web_search(self.messages)],
                                 [answer.delta])
        finally:
            await provider.aclose()

    async def test_hosted_mode_does_not_substitute_an_application_search(self):
        async def plain(*args, **kwargs):
            yield 'plain'

        for adapter in (ChatCompletionsAdapter, MessagesAdapter):
            provider = adapter(api_key='test', model='no-hosted-search')
            provider.configure_web_search({'coach_web_search_enabled': True}, hosted=True)
            provider.chat_stream = plain
            try:
                with patch('app.services.web_search.search_web', new=AsyncMock()) as search:
                    chunks = [part async for part in provider.chat_stream_auto_web_search(self.messages)]
                    self.assertEqual(chunks[0]['type'], 'web_search_notice')
                    self.assertEqual(chunks[-1], 'plain')
                    search.assert_not_awaited()
            finally:
                await provider.aclose()

    async def test_hosted_sources_require_completed_search_not_answer_prose(self):
        provider = ResponsesAdapter(api_key='test', model='gpt-4o')
        url = 'https://example.org/guide'
        item = {'type': 'web_search_call', 'status': 'completed',
                'action': {'type': 'search', 'sources': [{'url': url}, {'url': url}]}}
        endpoint = _ResponsesEndpoint(
            [{'type': 'response.output_item.done', 'item': item},
             {'type': 'response.completed', 'response': {'output': [item]}}],
            [{'type': 'response.completed', 'response': {'output': [{'type': 'message', 'content': url}]}}],
            [{'type': 'response.output_item.done', 'item': item}],
        )
        provider.client.responses = endpoint
        try:
            self.assertEqual([row['url'] for row in await provider.search_sources('topic', limit=5)], [url])
            self.assertEqual(endpoint.requests[0]['tool_choice'], 'required')
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, 'search_not_verified'):
                    await provider.search_sources('topic', limit=5)
        finally:
            await provider.aclose()

    def setUp(self):
        _TOOL_UNSUPPORTED.clear()
        self.messages = [{"role": "user", "content": "Explain Python decorators"}]
        self.results = [WebSearchResult(title="Official docs", url="https://example.org/guide", snippet="Example")]

    async def test_chat_streams_plain_answer_without_search(self):
        provider = ChatCompletionsAdapter(api_key="test", model="gpt-4o")
        provider.configure_web_search({"coach_web_search_enabled": True})
        create = AsyncMock(return_value=_Stream([_chat_chunk(text="Direct"), _chat_chunk(text=" reply")]))
        provider.client.chat.completions.create = create
        with patch("app.services.web_search.search_web", new=AsyncMock()) as search:
            chunks = [chunk async for chunk in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual(chunks, ["Direct", " reply"])
        search.assert_not_awaited()
        self.assertEqual(create.await_count, 1)
        self.assertEqual(create.await_args.kwargs["tool_choice"], "auto")

    async def test_chat_model_tool_use_yields_sources_and_then_answer(self):
        provider = ChatCompletionsAdapter(api_key="test", model="openai/gpt-5.1",
                                          base_url="https://relay.example/v1")
        provider.configure_web_search({"coach_web_search_enabled": True, "provider": "auto", "fallback_enabled": True})
        first = _Stream([
            _chat_chunk(tool_calls=[NS(index=0, id="call-1", type="function",
                                       function=NS(name="web_search", arguments='{"query":"Python docs"}'))]),
        ])
        second = _Stream([_chat_chunk(text="Verified answer")])
        create = AsyncMock(side_effect=[first, second])
        provider.client.chat.completions.create = create
        with patch("app.services.web_search.search_web", new=AsyncMock(return_value=self.results)) as search:
            chunks = [c async for c in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual([c for c in chunks if isinstance(c, str)], ["Verified answer"])
        self.assertEqual([c["type"] for c in chunks if isinstance(c, dict)],
                         ["web_search_notice", "web_search_results"])
        self.assertEqual(chunks[1]["results"][0]["url"], "https://example.org/guide")
        self.assertEqual(create.await_count, 2)
        self.assertEqual(create.await_args_list[0].kwargs["max_completion_tokens"], 16000)
        self.assertNotIn("temperature", create.await_args_list[0].kwargs)
        self.assertIn('"query": "Python docs"', create.await_args_list[1].kwargs["messages"][-1]["content"])
        search.assert_awaited_once()

    async def test_tool_unsupported_falls_back_and_uses_memory(self):
        provider = ChatCompletionsAdapter(api_key="test", model="relay-custom",
                                          base_url="https://relay.example/v1")
        provider.configure_web_search({"coach_web_search_enabled": True})
        request = httpx.Request('POST', provider.base_url)
        response = httpx.Response(400, request=request, json={'error': {'param': 'tools', 'code': 'unsupported_parameter'}})
        create = AsyncMock(side_effect=[
            httpx.HTTPStatusError('bad request', request=request, response=response),
            _Stream([_chat_chunk(text="plain")]),
            _Stream([_chat_chunk(text="cached")]),
        ])
        provider.client.chat.completions.create = create
        first = [c async for c in provider.chat_stream_auto_web_search(self.messages)]
        second = [c async for c in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual(first[-1], "plain")
        self.assertTrue(any(isinstance(c, dict) and c["type"] == "web_search_notice" for c in first))
        self.assertEqual(second, ["cached"])
        self.assertNotIn("tools", create.await_args_list[2].kwargs)
        self.assertEqual(create.await_count, 3)

    async def test_responses_auto_tool_does_not_force_search(self):
        provider = ResponsesAdapter(api_key="test", model="gpt-5")
        provider.configure_web_search({"coach_web_search_enabled": True})
        ep = _ResponsesEndpoint([
            NS(type="response.output_text.delta", delta="No search needed"),
            NS(type="response.completed", response=NS(status="completed")),
        ])
        provider.client.responses = ep
        with patch("app.services.web_search.search_web", new=AsyncMock()) as search:
            chunks = [c async for c in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual(chunks, ["No search needed"])
        self.assertEqual(ep.requests[0]["tool_choice"], "auto")
        search.assert_not_awaited()

    async def test_claude_messages_tool_use_and_result(self):
        captured = []
        def handler(request):
            body = json.loads(request.content)
            captured.append(body)
            if len(captured) == 1:
                events = [
                    {"type": "content_block_start", "index": 0, "content_block": {
                        "type": "tool_use", "id": "toolu_1", "name": "web_search", "input": {}}},
                    {"type": "content_block_delta", "index": 0, "delta": {
                        "type": "input_json_delta", "partial_json": '{"query":"Claude docs"}'}},
                    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                ]
            else:
                events = [
                    {"type": "content_block_delta", "index": 0, "delta": {
                        "type": "text_delta", "text": "Cited text"}},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                ]
            data = "".join("data: " + json.dumps(item) + "\n\n" for item in events)
            return httpx.Response(200, content=data)
        provider = MessagesAdapter(api_key="test", model="claude-sonnet-5")
        provider._http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider.configure_web_search({"coach_web_search_enabled": True})
        with patch("app.services.web_search.search_web", new=AsyncMock(return_value=self.results)) as search:
            chunks = [c async for c in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual([c for c in chunks if isinstance(c, str)], ["Cited text"])
        self.assertEqual([c["type"] for c in chunks if isinstance(c, dict)],
                         ["web_search_notice", "web_search_results"])
        self.assertEqual(len(captured), 2)
        self.assertNotIn("temperature", captured[0])
        self.assertEqual(captured[1]["messages"][-1]["content"][0]["tool_use_id"], "toolu_1")
        search.assert_awaited_once()


    async def test_claude_search_round_trips_thinking_redacted_text_and_tool_in_wire_order(self):
        captured = []

        def handler(request):
            body = json.loads(request.content)
            captured.append(body)
            if len(captured) == 1:
                events = [
                    {"type": "content_block_start", "index": 0,
                     "content_block": {"type": "thinking", "thinking": ""}},
                    {"type": "content_block_delta", "index": 0,
                     "delta": {"type": "thinking_delta", "thinking": "private thought"}},
                    {"type": "content_block_delta", "index": 0,
                     "delta": {"type": "signature_delta", "signature": "opaque_signature"}},
                    {"type": "content_block_start", "index": 1,
                     "content_block": {"type": "redacted_thinking", "data": "opaque_redacted_data"}},
                    {"type": "content_block_start", "index": 2,
                     "content_block": {"type": "thinking", "thinking": ""}},
                    {"type": "content_block_delta", "index": 2,
                     "delta": {"type": "signature_delta", "signature": "empty_thinking_signature"}},
                    {"type": "content_block_start", "index": 3,
                     "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 3,
                     "delta": {"type": "text_delta", "text": "Checking sources. "}},
                    {"type": "content_block_start", "index": 4,
                     "content_block": {"type": "tool_use", "id": "toolu_think",
                                       "name": "web_search", "input": {}}},
                    {"type": "content_block_delta", "index": 4,
                     "delta": {"type": "input_json_delta", "partial_json": '{"query":"Anthropic docs"}'}},
                    {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
                ]
            else:
                events = [
                    {"type": "content_block_start", "index": 0,
                     "content_block": {"type": "text", "text": ""}},
                    {"type": "content_block_delta", "index": 0,
                     "delta": {"type": "text_delta", "text": "Final answer"}},
                    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                ]
            return httpx.Response(200, content="".join(
                "data: " + json.dumps(event) + "\n\n" for event in events
            ))

        provider = MessagesAdapter(api_key="test", model="claude-sonnet-5")
        provider._http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.services.web_search.search_web", new=AsyncMock(return_value=self.results)):
            chunks = [chunk async for chunk in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual([chunk for chunk in chunks if isinstance(chunk, str)],
                         ["Checking sources. ", "Final answer"])
        self.assertEqual(len(captured), 2)
        self.assertEqual(captured[1]["messages"][-2]["content"], [
            {"type": "thinking", "thinking": "private thought", "signature": "opaque_signature"},
            {"type": "redacted_thinking", "data": "opaque_redacted_data"},
            {"type": "thinking", "thinking": "", "signature": "empty_thinking_signature"},
            {"type": "text", "text": "Checking sources. "},
            {"type": "tool_use", "id": "toolu_think", "name": "web_search",
             "input": {"query": "Anthropic docs"}},
        ])
        self.assertEqual(captured[1]["messages"][-1]["content"][0]["tool_use_id"], "toolu_think")

    async def test_responses_search_preserves_completed_reasoning_and_output_order(self):
        provider = ResponsesAdapter(api_key="test", model="gpt-5",
                                    base_url="https://relay.example/v1")
        provider.configure_web_search({"coach_web_search_enabled": True})
        raw_output = [
            NS(type="reasoning", id="rs_1", summary=[], encrypted_content="opaque_reasoning"),
            NS(type="message", id="msg_1", role="assistant", status="completed",
               content=[NS(type="output_text", text="Looking this up", annotations=[])]),
            NS(type="function_call", id="fc_1", call_id="call_search_1",
               name="web_search", arguments='{"query":"OpenAI documentation"}', status="completed"),
        ]
        ep = _ResponsesEndpoint([
            NS(type="response.output_text.delta", delta="Looking this up"),
            NS(type="response.output_item.added", output_index=2, item=raw_output[2]),
            NS(type="response.completed", response=NS(status="completed", output=raw_output)),
        ], [
            NS(type="response.output_text.delta", delta="Answered"),
            NS(type="response.completed", response=NS(status="completed", output=[])),
        ])
        provider.client.responses = ep
        with patch("app.services.web_search.search_web", new=AsyncMock(return_value=self.results)):
            chunks = [item async for item in provider.chat_stream_auto_web_search(self.messages)]

        self.assertEqual([item for item in chunks if isinstance(item, str)],
                         ["Looking this up", "Answered"])
        self.assertEqual(len(ep.requests), 2)
        second_items = ep.requests[1]["input"]
        self.assertEqual(second_items[1:4], [
            {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque_reasoning"},
            {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": "Looking this up", "annotations": []}]},
            {"type": "function_call", "id": "fc_1", "call_id": "call_search_1",
             "name": "web_search", "arguments": '{"query":"OpenAI documentation"}', "status": "completed"},
        ])
        self.assertEqual(second_items[4]["type"], "function_call_output")
        self.assertEqual(second_items[4]["call_id"], "call_search_1")
        self.assertEqual(len([i for i in second_items if i.get("type") == "function_call"]), 1)

    async def test_responses_search_preserves_reasoning_when_completed_output_missing(self):
        provider = ResponsesAdapter(api_key="test", model="gpt-5",
                                    base_url="https://relay.example/v1")
        provider.configure_web_search({"coach_web_search_enabled": True})
        ep = _ResponsesEndpoint([
            NS(type="response.output_item.done", output_index=0,
               item=NS(type="reasoning", id="rs_2", encrypted_content="opaque_2", summary=[])),
            NS(type="response.output_item.done", output_index=1,
               item=NS(type="function_call", id="fc_2", call_id="call_2",
                       name="web_search", arguments='{"query":"test"}')),
            NS(type="response.completed", response=NS(status="completed")),
        ], [
            NS(type="response.output_text.delta", delta="result"),
        ])
        provider.client.responses = ep
        with patch("app.services.web_search.search_web", new=AsyncMock(return_value=self.results)):
            _ = [chunk async for chunk in provider.chat_stream_auto_web_search(self.messages)]
        self.assertEqual([x["type"] for x in ep.requests[1]["input"][-3:]],
                         ["reasoning", "function_call", "function_call_output"])
        self.assertEqual(ep.requests[1]["input"][-3]["encrypted_content"], "opaque_2")

if __name__ == "__main__":
    unittest.main()
