"""Chat Completions tool-message codec."""
from __future__ import annotations
import json
from typing import Any
from app.ai.protocols import CHAT_COMPLETIONS
from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.request_params import request_parameters
from app.ai.tool_compat import Endpoint
from .base import AssistantTurn, NormalizedEvent, ToolCallAssembler, same_wire, tool_choice_value
from .messages import multimodal_messages
from app.utils.async_cleanup import close_stream


class ChatCompletionsCodec:
    protocol = CHAT_COMPLETIONS

    def build_request(self, *, model: str, messages: list[dict], tools: list[dict],
                      profile: ModelProfile, tool_choice: str = 'auto',
                      input_tokens: int = 0, tool_tokens: int = 0,
                      temperature: float | None = 0.7, base_url: Endpoint = '',
                      reasoning_effort: str | None = None) -> dict:
        choice = tool_choice_value(tool_choice)
        base_url = getattr(self, 'capability_scope', None) or base_url
        budget = compute_budget(profile, input_tokens=input_tokens, tool_tokens=tool_tokens)
        if budget.output_limit <= 0:
            raise ValueError('No output tokens fit in the model context')
        body = {'model': model, 'messages': multimodal_messages(messages, profile, self.protocol), 'stream': True,
                **request_parameters(self.protocol, model, temperature, budget.output_limit, base_url=base_url, reasoning_effort=reasoning_effort)}
        if tools:
            body['tools'] = tools
            body['tool_choice'] = choice
        elif choice == 'required':
            raise ValueError('Required tool choice needs nonempty tools')
        return body

    def replay_assistant(self, turn: AssistantTurn, *, model: str) -> list[dict]:
        if same_wire(turn, self.protocol, model) and turn.raw:
            return list(turn.raw)
        message: dict[str, Any] = {'role': 'assistant', 'content': turn.text or None}
        if same_wire(turn, self.protocol, model) and turn.tool_calls:
            message['tool_calls'] = [dict(call) for call in turn.tool_calls]
            if turn.opaque:
                message.update(turn.opaque[0])
        return [message]

    def tool_results(self, results: list[dict]) -> list[dict]:
        return [{'role': 'tool', 'tool_call_id': result['id'],
                 'name': result['name'], 'content': str(result['content'])}
                for result in results]

    def parse_event(self, event: dict) -> list[NormalizedEvent]:
        events: list[NormalizedEvent] = []
        for choice in event.get('choices') or []:
            delta = choice.get('delta') or {}
            if delta.get('content'):
                events.append(NormalizedEvent('TextDelta', {'text': delta['content']}))
            if delta.get('reasoning_content') is not None:
                events.append(NormalizedEvent('Opaque', {'raw': {'reasoning_content': delta['reasoning_content']}}))
            else:
                alt_reasoning = delta.get('reasoning') or delta.get('reasoning_text')
                if isinstance(alt_reasoning, str) and alt_reasoning:
                    events.append(NormalizedEvent('ThinkingDelta', {'text': alt_reasoning}))
            for call in delta.get('tool_calls') or []:
                index = call.get('index', 0)
                if 'id' in call or (call.get('function') or {}).get('name'):
                    events.append(NormalizedEvent('ToolCallStart', {'index': index, 'id': call.get('id'), 'name': (call.get('function') or {}).get('name')}))
                fragment = (call.get('function') or {}).get('arguments')
                if fragment:
                    events.append(NormalizedEvent('ToolCallArgsDelta', {'index': index, 'fragment': fragment}))
            if choice.get('finish_reason'):
                reason = choice['finish_reason']
                events.append(NormalizedEvent('Stop', {'reason': {'tool_calls': 'tool_use', 'length': 'max_tokens', 'stop': 'end', 'content_filter': 'content_filter'}.get(reason, reason)}))
        usage = event.get('usage')
        if usage:
            events.append(NormalizedEvent('Usage', {'input_tokens': usage.get('prompt_tokens', 0), 'output_tokens': usage.get('completion_tokens', 0), 'cached_input_tokens': (usage.get('prompt_tokens_details') or {}).get('cached_tokens', 0)}))
        return events

    async def stream(self, client, body: dict):
        """Normalize actual OpenAI SDK Chat Completions streaming chunks."""
        assembler = ToolCallAssembler()
        stream = await client.chat.completions.create(**body)
        try:
            async for chunk in stream:
                data = chunk.model_dump(exclude_none=True) if hasattr(chunk, 'model_dump') else chunk
                for event in assembler.accept(self.parse_event(data)):
                    yield event
        finally:
            await close_stream(stream)
