"""Gemini GenerateContent: the coach runtime owns all function execution."""
from __future__ import annotations

import base64
import inspect
import json
from typing import TYPE_CHECKING
from uuid import uuid4

from google.genai import types

from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.protocols import GEMINI_GENERATE_CONTENT
from app.ai.request_params import request_parameters
from app.ai.tool_compat import Endpoint
from app.utils.ai_errors import AIProviderResponseError
from app.utils.async_cleanup import close_stream
from .base import AssistantTurn, NormalizedEvent, same_wire, tool_choice_value
from .messages import multimodal_messages

if TYPE_CHECKING:
    from app.services.tool_registry import ToolSpec


def gemini_tool_schema(spec: ToolSpec) -> dict:
    """One FunctionDeclaration with inlined JSON Schema for universal compatibility."""
    from app.services.tool_registry import inline_json_schema

    schema = inline_json_schema(spec.arguments.model_json_schema())
    declaration = {'name': spec.name, 'description': spec.description}
    if schema.get('properties'):
        declaration['parameters_json_schema'] = {**schema, 'additionalProperties': False}
    return declaration


def gemini_content_parts(content) -> list[types.Part]:
    """Share the same text, inline image and URI handling with plain chat."""
    if not isinstance(content, list):
        return [types.Part.from_text(text=str(content or ''))]
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get('type') in ('text', 'input_text'):
            parts.append(types.Part.from_text(text=block.get('text', '')))
        elif block.get('type') in ('image_url', 'input_image'):
            url = block.get('image_url') or ''
            url = url.get('url', '') if isinstance(url, dict) else url
            if url.startswith('data:'):
                header, sep, data = url.partition(',')
                if sep and header.endswith(';base64') and header[5:].startswith('image/'):
                    parts.append(types.Part.from_bytes(
                        data=base64.b64decode(data, validate=True), mime_type=header[5:-7]))
            elif url.startswith(('https://', 'http://', 'gs://')):
                parts.append(types.Part.from_uri(file_uri=url))
    return parts


def gemini_usage(usage) -> dict:
    """Gemini counts tool prompts and generated thoughts separately."""
    inputs = (getattr(usage, 'prompt_token_count', 0) or 0) + (getattr(usage, 'tool_use_prompt_token_count', 0) or 0)
    outputs = (getattr(usage, 'candidates_token_count', 0) or 0) + (getattr(usage, 'thoughts_token_count', 0) or 0)
    return {'input_tokens': inputs, 'output_tokens': outputs,
            'total_tokens': getattr(usage, 'total_token_count', 0) or inputs + outputs}


def _chat_call_part(call: dict) -> types.Part:
    function = call.get('function', call)
    args = function.get('arguments', {})
    if isinstance(args, str):
        args = json.loads(args)
    return types.Part(function_call=types.FunctionCall(
        id=call.get('id'), name=function['name'], args=args))


def _contents(messages: list[dict]) -> list[types.Content]:
    """Group parallel responses in call order, preserving optional wire IDs."""
    contents = []
    history = iter(messages)
    for message in history:
        role = message['role']
        if role == 'tool':
            raise ValueError('Gemini function result without a matching call')
        if role == 'model':  # Same-wire replay; never merge or move signed parts.
            parts = [types.Part.model_validate(part) for part in message['parts']]
        else:
            content = message.get('content')
            parts = gemini_content_parts(content) if content else []
            if role == 'assistant':
                parts.extend(_chat_call_part(call) for call in message.get('tool_calls') or [])
        if not parts:
            continue
        contents.append(types.Content(role='model' if role in ('assistant', 'model') else 'user', parts=parts))
        calls = [part.function_call for part in parts if part.function_call is not None]
        if not calls:
            continue
        # A Gemini call may have no ID. The runtime still needs a unique local
        # receipt ID, which must not be injected into the signed model output.
        ids = message.get('_call_ids') or [call.id for call in calls]
        results = {}
        for _ in calls:
            result = next(history, {})
            if result.get('role') != 'tool':
                raise ValueError('Missing Gemini function result')
            results[result['tool_call_id']] = result
        responses = []
        for call_id, call in zip(ids, calls, strict=True):
            result = results.pop(call_id, None)
            if result is None or result.get('name', call.name) != call.name:
                raise ValueError('Mismatched Gemini function result')
            responses.append(types.Part(function_response=types.FunctionResponse(
                name=call.name, id=call.id, response={'output': result['content']})))
        contents.append(types.Content(role='user', parts=responses))
    return contents


class GeminiCodec:
    protocol = GEMINI_GENERATE_CONTENT

    def build_request(self, *, model: str, messages: list[dict], tools: list[dict],
                      profile: ModelProfile, tool_choice: str = 'auto', input_tokens: int = 0,
                      tool_tokens: int = 0, temperature: float | None = 0.7,
                      system_prompt: str | None = None, base_url: Endpoint = '',
                      reasoning_effort: str | None = None) -> dict:
        choice = tool_choice_value(tool_choice)
        budget = compute_budget(profile, input_tokens=input_tokens, tool_tokens=tool_tokens)
        if budget.output_limit <= 0:
            raise ValueError('No output tokens fit in the model context')
        # Keep generation fields flat until stream() so the runtime's one-shot
        # parameter compatibility retry sees the same fields as plain chat.
        params = request_parameters(self.protocol, model, temperature, budget.output_limit,
                                    base_url=getattr(self, 'capability_scope', None) or base_url,
                                    reasoning_effort=reasoning_effort)
        instructions = [system_prompt] if system_prompt else []
        history = []
        for message in multimodal_messages(messages, profile, self.protocol):
            if message.get('role') in ('system', 'developer'):
                instructions.extend(p.text for p in gemini_content_parts(message['content']) if p.text)
            else:
                history.append(message)
        if instructions:
            params['system_instruction'] = '\n\n'.join(instructions)
        if tools:
            mode = {'auto': 'AUTO', 'none': 'NONE', 'required': 'ANY'}[choice]
            params['tools'] = [{'function_declarations': tools}]
            params['tool_config'] = {'function_calling_config': {'mode': mode}}
        elif choice == 'required':
            raise ValueError('Required tool choice needs nonempty tools')
        return {'model': model, 'contents': _contents(history), **params}

    def replay_assistant(self, turn: AssistantTurn, *, model: str) -> list[dict]:
        if same_wire(turn, self.protocol, model):
            parts = [item['raw'] for item in turn.opaque]
            if parts:
                return [{'role': 'model', 'parts': parts,
                         '_call_ids': [call['id'] for call in turn.tool_calls]}]
            if turn.raw:
                return list(turn.raw)
            if turn.tool_calls:
                return [{'role': 'assistant', 'content': turn.text, 'tool_calls': turn.tool_calls}]
        return [{'role': 'assistant', 'content': turn.text}] if turn.text else []

    def tool_results(self, results: list[dict]) -> list[dict]:
        # Keep the compactable runtime representation until build_request().
        return [{'role': 'tool', 'tool_call_id': r['id'], 'name': r['name'], 'content': r['content']}
                for r in results]

    def parse_event(self, event) -> list[NormalizedEvent]:
        if isinstance(event, dict) and 'error' in event:
            raise AIProviderResponseError(event['error'])
        chunk = types.GenerateContentResponse.model_validate(event)
        events = []
        candidate = next((c for c in chunk.candidates or [] if c.index in (None, 0)), None)
        if chunk.prompt_feedback and chunk.prompt_feedback.block_reason:
            events.append(NormalizedEvent('Stop', {'reason': 'blocked'}))
        elif candidate:
            parts = candidate.content.parts if candidate.content else None
            for part in parts or []:
                # Keep exact boundaries, including thought-only and empty signed
                # parts, out of visible text, tool arguments and receipt logs.
                events.append(NormalizedEvent('Opaque', {'raw': part.model_dump(exclude_none=True, mode='json')}))
                if part.text and part.thought:
                    events.append(NormalizedEvent('ThinkingDelta', {'text': part.text}))
                elif part.text:
                    events.append(NormalizedEvent('TextDelta', {'text': part.text}))
                call = part.function_call
                if call is not None:
                    if not call.name or call.partial_args or call.will_continue:
                        raise ValueError('Incomplete Gemini function call')
                    events.append(NormalizedEvent('ToolCallDone', {
                        'id': call.id or f'gemini-{uuid4().hex}', 'name': call.name,
                        'arguments': call.args or {},
                    }))
            if candidate.finish_reason:
                reason = candidate.finish_reason.value
                if reason in ('MALFORMED_FUNCTION_CALL', 'UNEXPECTED_TOOL_CALL', 'TOO_MANY_TOOL_CALLS'):
                    raise ValueError('Gemini returned an invalid function call')
                if reason != 'FINISH_REASON_UNSPECIFIED':
                    stop = {'STOP': 'end', 'MAX_TOKENS': 'max_tokens', 'SAFETY': 'safety'}
                    events.append(NormalizedEvent('Stop', {'reason': stop.get(reason, 'blocked')}))
        usage = chunk.usage_metadata
        if usage:
            events.append(NormalizedEvent('Usage', {
                **gemini_usage(usage), 'cached_input_tokens': usage.cached_content_token_count or 0,
            }))
        return events

    async def stream(self, client, body: dict):
        # provider_events passes the provider; SDK-only callers pass its client.
        if not hasattr(client, 'aio'):
            if hasattr(client, 'clear_last_usage'):
                client.clear_last_usage()
            client = client.client
        params = dict(body)
        model, contents = params.pop('model'), params.pop('contents')
        config = types.GenerateContentConfig(**params, automatic_function_calling={'disable': True})
        stream = client.aio.models.generate_content_stream(model=model, contents=contents, config=config)
        if inspect.isawaitable(stream):
            stream = await stream
        calls = {}
        reason = None
        try:
            async for chunk in stream:
                for event in self.parse_event(chunk):
                    if event.type == 'Stop':
                        if reason in (None, 'end'):
                            reason = event.data['reason']
                    elif event.type == 'ToolCallDone':
                        call_id = event.data['id']
                        if call_id in calls:
                            raise ValueError('Duplicate Gemini function call ID')
                        calls[call_id] = event
                    else:
                        yield event
        finally:
            await close_stream(stream)
        # A complete-looking call can precede a blocked/truncated final chunk.
        # Never release a batch for execution on premature EOF or a failed stop.
        if calls and reason not in ('max_tokens', 'safety', 'blocked'):
            if reason != 'end' or not config.tools or config.tool_config.function_calling_config.mode == 'NONE':
                raise ValueError('Unexpected or unfinished Gemini function call')
            for event in calls.values():
                yield event
            reason = 'tool_use'
        if reason:
            yield NormalizedEvent('Stop', {'reason': reason})
