"""Anthropic Messages codec, including strict tool history and opaque replay."""
from __future__ import annotations
from app.ai.protocols import MESSAGES
from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.request_params import request_parameters
from app.utils.ai_errors import AIProviderResponseError
from .base import AssistantTurn, NormalizedEvent, ToolCallAssembler, same_wire, tool_choice_value


class MessagesCodec:
    protocol = MESSAGES

    def build_request(self, *, model: str, messages: list[dict], tools: list[dict],
                      profile: ModelProfile, tool_choice: str = 'auto', input_tokens: int = 0,
                      tool_tokens: int = 0, temperature: float | None = 0.7,
                      system_prompt: str | None = None, base_url: str = '') -> dict:
        choice = tool_choice_value(tool_choice)
        if any(block.get('type') in ('tool_use', 'tool_result')
               for msg in messages for block in (msg.get('content') if isinstance(msg.get('content'), list) else []) if isinstance(block, dict)) and not tools:
            raise ValueError('Anthropic tools required when history contains tool blocks')
        budget = compute_budget(profile, input_tokens=input_tokens, tool_tokens=tool_tokens)
        if budget.output_limit <= 0:
            raise ValueError('No output tokens fit in the model context')
        # Work on copies so cache hints never mutate a saved wire transcript.
        wire_messages = [{**message, 'content': [dict(item) for item in message['content']]}
                         if isinstance(message.get('content'), list) else dict(message)
                         for message in messages]
        if profile.prompt_cache == 'anthropic':
            for message in reversed(wire_messages):
                blocks = message.get('content')
                if not isinstance(blocks, list):
                    continue
                # Do not mutate tool_use/results or signed thinking payloads.
                for block in reversed(blocks):
                    if block.get('type') == 'text':
                        block['cache_control'] = {'type': 'ephemeral'}
                        break
                else:
                    continue
                break
        body = {'model': model, 'messages': wire_messages, 'stream': True,
                **request_parameters(self.protocol, model, temperature, budget.output_limit, base_url=base_url)}
        if system_prompt:
            body['system'] = [{'type': 'text', 'text': system_prompt, 'cache_control': {'type': 'ephemeral'}}] if profile.prompt_cache == 'anthropic' else system_prompt
        if tools:
            body['tools'] = tools
            body['tool_choice'] = {'type': choice.replace('required', 'any')}
        elif choice == 'required':
            raise ValueError('Required tool choice needs nonempty tools')
        return body

    def replay_assistant(self, turn: AssistantTurn, *, model: str) -> list[dict]:
        if same_wire(turn, self.protocol, model) and turn.raw:
            return [{'role': 'assistant', 'content': [dict(item) for item in turn.raw]}]
        return [{'role': 'assistant', 'content': [{'type': 'text', 'text': turn.text}]}] if turn.text else []

    def tool_results(self, results: list[dict]) -> list[dict]:
        blocks = [{'type': 'tool_result', 'tool_use_id': result['id'], 'content': str(result['content'])}
                  for result in results]
        return [{'role': 'user', 'content': blocks}] if blocks else []

    def parse_event(self, event: dict) -> list[NormalizedEvent]:
        kind = event.get('type')
        if kind == 'error':
            raise AIProviderResponseError(event.get('error'))
        index = event.get('index')
        if kind == 'content_block_start':
            block = event.get('content_block') or {}
            if block.get('type') == 'tool_use':
                return [NormalizedEvent('ToolCallStart', {'id': block.get('id'), 'name': block.get('name'), 'index': index})]
            if block.get('type') in ('thinking', 'redacted_thinking'):
                return [NormalizedEvent('Opaque', {'raw': dict(block), 'index': index})]
        if kind == 'content_block_delta':
            delta = event.get('delta') or {}
            if delta.get('type') == 'text_delta':
                return [NormalizedEvent('TextDelta', {'text': delta.get('text', '')})]
            if delta.get('type') == 'input_json_delta':
                return [NormalizedEvent('ToolCallArgsDelta', {'index': index, 'fragment': delta.get('partial_json', '')})]
            if delta.get('type') in ('thinking_delta', 'signature_delta'):
                return [NormalizedEvent('Opaque', {'raw': dict(delta), 'index': index})]
        if kind == 'message_delta':
            reason = (event.get('delta') or {}).get('stop_reason')
            if reason:
                return [NormalizedEvent('Stop', {'reason': {'end_turn': 'end', 'tool_use': 'tool_use', 'max_tokens': 'max_tokens'}.get(reason, reason)})]
        if kind == 'message_start':
            usage = (event.get('message') or {}).get('usage') or {}
            return [NormalizedEvent('Usage', {'input_tokens': usage.get('input_tokens', 0), 'output_tokens': usage.get('output_tokens', 0), 'cached_input_tokens': usage.get('cache_read_input_tokens', 0)})]
        return []

    async def stream(self, client, body: dict):
        """Normalize Anthropic SDK Messages events without reconverting history."""
        assembler = ToolCallAssembler()
        stream = await client.messages.create(**body)
        async for event in stream:
            data = event.model_dump(exclude_none=True) if hasattr(event, 'model_dump') else event
            for normalized in assembler.accept(self.parse_event(data)):
                yield normalized
