"""Anthropic strict fake-server contract: forced fourth round retains tools and wire blocks."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from app.ai.protocol_adapters import MessagesAdapter


class ClaudeFourthRoundContract(unittest.IsolatedAsyncioTestCase):
    async def test_fourth_round_keeps_tools_and_opaque_blocks_without_double_conversion(self):
        requests = []

        def handler(request):
            payload = json.loads(request.content)
            requests.append(payload)
            assert payload.get('tools'), 'tool history requires tool declarations'
            assert payload['tool_choice'] == {'type': 'none' if len(requests) == 4 else 'auto'}
            if len(requests) > 1:
                last_assistant = payload['messages'][-2]['content']
                assert last_assistant[0]['type'] == 'thinking'
                assert last_assistant[0]['signature'] == f'sig-{len(requests)-1}'
                assert last_assistant[1]['type'] == 'tool_use'
                assert payload['messages'][-1]['content'][0]['tool_use_id'] == f'id-{len(requests)-1}'
            if len(requests) == 4:
                events = [
                    {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
                    {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': 'final answer'}},
                    {'type': 'message_delta', 'delta': {'stop_reason': 'end_turn'}},
                ]
            else:
                n = len(requests)
                events = [
                    {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'thinking', 'thinking': f'reason-{n}', 'signature': f'sig-{n}'}},
                    {'type': 'content_block_start', 'index': 1, 'content_block': {'type': 'tool_use', 'id': f'id-{n}', 'name': 'web_search', 'input': {'query': f'q{n}'}}},
                    {'type': 'message_delta', 'delta': {'stop_reason': 'tool_use'}},
                ]
            return httpx.Response(200, content=''.join('data: '+json.dumps(e)+'\n\n' for e in events), headers={'content-type': 'text/event-stream'})

        # Intentionally no "claude" in the model ID: double conversion would
        # previously replace the opaque wire-format blocks with image placeholders.
        provider = MessagesAdapter(api_key='test', model='relay-model')
        provider._http_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider.configure_web_search({'coach_web_search_enabled': True})
        with patch.object(provider, '_local_web_search_tool', new=AsyncMock(return_value='search-result')):
            chunks = [part async for part in provider.chat_stream_auto_web_search([{'role':'user','content':'Find it'}])]
        self.assertIn('final answer', chunks)
        self.assertEqual(len(requests), 4)
        self.assertEqual(requests[3]['messages'][-2]['content'][0]['thinking'], 'reason-3')
