"""Tool images are transient vision input, never durable tool receipts."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.ai.codecs import ChatCompletionsCodec, MessagesCodec, ResponsesCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.protocols import CHAT_COMPLETIONS, MESSAGES, RESPONSES
from app.ai.turn_runtime import (
    TOOL_VISION_MARKER, TOOL_VISION_RELEASED, compact_old_tool_results, run_turn,
)
from app.services.coach_chat_store import IMAGE_TOKEN_RESERVE, estimate_wire_messages
from app.services.tool_registry import ToolArguments, ToolSpec


class ImageArguments(ToolArguments):
    material_id: int
    asset_path: str


CODECS = (ChatCompletionsCodec, ResponsesCodec, MessagesCodec)
URL = '/api/materials/1/assets/a.png'


def image_blocks(body):
    return [
        block for msg in body.get('messages', body.get('input', []))
        for block in (msg.get('content') if isinstance(msg.get('content'), list) else [])
        if block.get('type') in ('image_url', 'input_image', 'image')
    ]


class MultimodalToolLoopTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, codec_class, *, rounds=1, images=True, repeat=False,
                      attachments=None, parallel=False):
        codec = codec_class()
        model = 'claude-sonnet-4' if codec.protocol == MESSAGES else 'gpt-5'
        provider = SimpleNamespace(
            codec=codec, model=model, model_profile=resolve_profile(
                '', model, user={'supports_images': images, 'prompt_cache': 'anthropic'}))
        bodies, records, events, originals, executions = [], [], [], [], []

        async def stream(provider, codec, body):
            bodies.append(copy.deepcopy(body))
            number = len(bodies)
            if number <= rounds:
                for index in range(2 if parallel else 1):
                    yield NormalizedEvent('ToolCallDone', {
                        'id': f'call-{number}-{index}', 'name': 'inspect_material_image',
                        'arguments': {'material_id': 1,
                                      'asset_path': 'a.png' if repeat else f'{number}-{index}.png'},
                    })
            else:
                yield NormalizedEvent('TextDelta', {'text': '完成'})

        async def execute(name, args):
            executions.append(args)
            value = {'url': URL, 'title': '架构图', '_vision_attachments': (
                copy.deepcopy(attachments) if attachments is not None else [
                    {'data_url': f'data:image/png;base64,cGF5bG9hZA{len(executions)}=',
                     'label': '架构图', 'url': URL}])}
            originals.append(copy.deepcopy(value))
            # Keep the actual dict to prove call_tool does not mutate it.
            originals.append(value)
            return value

        async def persist(record):
            records.append(copy.deepcopy(record))

        async for event in run_turn(
            provider=provider, messages=[{'role': 'user', 'content': '查看原图'}],
            system_prompt='system', user_id=1, execute=execute,
            enabled_tools={'inspect_material_image': ToolSpec(
                'inspect_material_image', '读取资料原图', ImageArguments, label='资料原图')},
            stream_transport=stream, on_tool_receipt=persist,
        ):
            events.append(event)
        for index in range(0, len(originals), 2):
            self.assertEqual(originals[index], originals[index + 1])
        return bodies, records, events, executions

    async def test_native_images_and_safe_durable_receipts_all_protocols(self):
        for codec in CODECS:
            with self.subTest(codec=codec.__name__):
                bodies, records, events, _ = await self.collect(codec)
                self.assertEqual(len(bodies), 2)
                serialized = json.dumps(records, ensure_ascii=False)
                self.assertNotIn('_vision_attachments', serialized)
                self.assertNotIn('base64', serialized)
                self.assertIn(URL, serialized)
                self.assertEqual(records[0]['result_digest'], '已读取原图《架构图》')
                self.assertIn('1-0.png', next(
                    e['preview'] for e in events if isinstance(e, dict)
                    and e.get('type') == 'tool_call_started'))
                wire = bodies[1].get('messages', bodies[1].get('input'))
                blocks = image_blocks(bodies[1])
                self.assertEqual(len(blocks), 1)
                expected = {CHAT_COMPLETIONS: 'image_url', RESPONSES: 'input_image',
                            MESSAGES: 'image'}[codec.protocol]
                self.assertEqual(blocks[0]['type'], expected)
                self.assertNotIn('_vision_attachments', json.dumps(wire))
                tool_texts = []
                for msg in wire:
                    if msg.get('role') == 'tool':
                        tool_texts.append(msg['content'])
                    if msg.get('type') == 'function_call_output':
                        tool_texts.append(msg['output'])
                    if isinstance(msg.get('content'), list):
                        tool_texts.extend(b['content'] for b in msg['content']
                                          if b.get('type') == 'tool_result')
                self.assertTrue(tool_texts)
                self.assertNotIn('base64', str(tool_texts))
                if codec.protocol == MESSAGES:
                    self.assertEqual(blocks[0]['source'], {
                        'type': 'base64', 'media_type': 'image/png', 'data': 'cGF5bG9hZA1='})
                    self.assertEqual([b['type'] for b in wire[-1]['content']],
                                     ['tool_result', 'text', 'image'])
                    self.assertEqual(wire[-1]['content'][1]['cache_control'],
                                     {'type': 'ephemeral'})
                    roles = [m['role'] for m in wire]
                    self.assertFalse(any(a == b == 'user' for a, b in zip(roles, roles[1:])))
                elif codec.protocol == RESPONSES:
                    self.assertEqual(blocks[0]['image_url'], 'data:image/png;base64,cGF5bG9hZA1=')
                else:
                    self.assertEqual(blocks[0]['image_url']['url'],
                                     'data:image/png;base64,cGF5bG9hZA1=')

    async def test_nonvision_profiles_never_receive_images(self):
        for codec in CODECS:
            with self.subTest(codec=codec.__name__):
                bodies, records, _, _ = await self.collect(codec, images=False)
                self.assertFalse(image_blocks(bodies[1]))
                self.assertNotIn('base64', json.dumps(bodies[1]))
                self.assertNotIn('_vision_attachments', json.dumps(records))

    async def test_multiround_releases_previous_image_only(self):
        for codec in CODECS:
            with self.subTest(codec=codec.__name__):
                bodies, _, _, _ = await self.collect(codec, rounds=2)
                self.assertEqual(len(image_blocks(bodies[1])), 1)
                self.assertEqual(len(image_blocks(bodies[2])), 1)
                latest = json.dumps(bodies[2], ensure_ascii=False)
                self.assertIn(TOOL_VISION_RELEASED, latest)
                self.assertNotIn('cGF5bG9hZA1=', latest)
                self.assertIn('cGF5bG9hZA2=', latest)

    async def test_cached_recall_restores_attachments(self):
        for codec in CODECS:
            with self.subTest(codec=codec.__name__):
                bodies, records, _, executions = await self.collect(codec, rounds=2, repeat=True)
                self.assertEqual(len(executions), 1)
                self.assertEqual([r['status'] for r in records], ['ok', 'cached'])
                self.assertEqual(len(image_blocks(bodies[2])), 1)
                self.assertIn(TOOL_VISION_RELEASED,
                              json.dumps(bodies[2], ensure_ascii=False))

    async def test_attachment_validation_and_round_cap(self):
        attachments = [None, {}, {'data_url': 'https://example.test/a.png'},
                       {'data_url': 'data:text/plain;base64,YQ=='},
                       {'data_url': 'data:image/png,not-base64'}]
        for index in range(7):
            attachments.append({'data_url': f'data:image/png;base64,aW1hZ2U{index}=',
                                'label': '图', 'url': URL, 'detail': 'invalid'})
        for codec in CODECS:
            with self.subTest(codec=codec.__name__):
                bodies, records, _, _ = await self.collect(
                    codec, attachments=attachments, parallel=True)
                blocks = image_blocks(bodies[1])
                self.assertEqual(len(blocks), 4)
                self.assertNotIn('base64', json.dumps(records))
                for block in blocks:
                    if block['type'] == 'input_image':
                        self.assertEqual(block['detail'], 'auto')
                    elif block['type'] == 'image_url':
                        self.assertEqual(block['image_url']['detail'], 'auto')

    def test_compaction_releases_injected_images_but_preserves_uploads(self):
        for protocol in (CHAT_COMPLETIONS, RESPONSES, MESSAGES):
            history = [
                {'role': 'user', 'content': [
                    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,UPLOAD'}}]},
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': TOOL_VISION_MARKER + ' 图片'},
                    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,OLD'}}]},
                {'role': 'user', 'content': [
                    {'type': 'text', 'text': TOOL_VISION_MARKER + ' 图片'},
                    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,NEW'}}]},
            ]
            original = copy.deepcopy(history)
            compacted, count = compact_old_tool_results(history, protocol, keep_latest=1)
            self.assertEqual(count, 1)
            self.assertIn('UPLOAD', str(compacted))
            self.assertIn('NEW', str(compacted))
            self.assertNotIn('OLD', str(compacted))
            self.assertIn(TOOL_VISION_RELEASED, str(compacted))
            self.assertEqual(history, original)

    def test_estimator_strips_all_native_images_without_mutation(self):
        for kind in ('image_url', 'input_image', 'image'):
            block = {'type': kind}
            if kind == 'image':
                block['source'] = {'type': 'base64', 'media_type': 'image/png',
                                   'data': 'a' * 100000}
            else:
                block['image_url'] = {'url': 'data:image/png;base64,' + 'a' * 100000}
            messages = [{'role': 'user', 'content': [block]}]
            original = copy.deepcopy(messages)
            with patch('app.services.coach_chat_store.estimate_tokens', return_value=7) as estimator:
                self.assertEqual(estimate_wire_messages(messages), 7 + IMAGE_TOKEN_RESERVE)
                text = estimator.call_args.args[0]
                self.assertIn('[image]', text)
                self.assertLess(len(text), 100)
                self.assertNotIn('base64', text)
            self.assertEqual(messages, original)


if __name__ == '__main__':
    unittest.main()
