"""Stateless Responses codec: replay all output items, including encrypted reasoning."""
from __future__ import annotations
from contextlib import aclosing
from app.ai.protocols import RESPONSES
from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.request_params import request_parameters
from app.utils.ai_errors import AIProviderResponseError
from .base import AssistantTurn, NormalizedEvent, ToolCallAssembler, same_wire, tool_choice_value


class ResponsesCodec:
    protocol = RESPONSES

    def build_request(self, *, model: str, messages: list[dict], tools: list[dict],
                      profile: ModelProfile, tool_choice: str = 'auto', input_tokens: int = 0,
                      tool_tokens: int = 0, temperature: float | None = 0.7,
                      supported_optional: set[str] | None = None, base_url: str = '') -> dict:
        choice = tool_choice_value(tool_choice)
        budget = compute_budget(profile, input_tokens=input_tokens, tool_tokens=tool_tokens)
        if budget.output_limit <= 0:
            raise ValueError('No output tokens fit in the model context')
        body = {'model': model, 'input': messages, 'stream': True,
                **request_parameters(self.protocol, model, temperature, budget.output_limit, base_url=base_url)}
        optional = {'store', 'include'} if supported_optional is None else supported_optional
        if 'store' in optional:
            body['store'] = False
        if 'include' in optional:
            body['include'] = ['reasoning.encrypted_content']
        if tools:
            body['tools'] = tools
            body['tool_choice'] = choice
        elif choice == 'required':
            raise ValueError('Required tool choice needs nonempty tools')
        return body

    def replay_assistant(self, turn: AssistantTurn, *, model: str) -> list[dict]:
        if same_wire(turn, self.protocol, model) and turn.raw:
            return [dict(item) for item in turn.raw]
        return [{'role': 'assistant', 'content': turn.text}] if turn.text else []

    def tool_results(self, results: list[dict]) -> list[dict]:
        return [{'type': 'function_call_output', 'call_id': result['id'], 'output': str(result['content'])}
                for result in results]

    def parse_event(self, event: dict) -> list[NormalizedEvent]:
        kind = event.get('type', '')
        if kind == 'response.failed':
            raise AIProviderResponseError((event.get('response') or {}).get('error'))
        if kind == 'error':
            raise AIProviderResponseError(event.get('error', event))
        if kind == 'response.output_text.delta':
            return [NormalizedEvent('TextDelta', {'text': event.get('delta', '')})]
        if kind == 'response.output_item.added':
            item = event.get('item') or {}
            if item.get('type') == 'function_call':
                return [NormalizedEvent('ToolCallStart', {'id': item.get('call_id'), 'name': item.get('name'), 'index': event.get('output_index')})]
            # Reasoning is incomplete here; replay only output_item.done.
        if kind == 'response.function_call_arguments.delta':
            return [NormalizedEvent('ToolCallArgsDelta', {'index': event.get('output_index'), 'fragment': event.get('delta', '')})]
        if kind == 'response.output_item.done':
            item = event.get('item') or {}
            if item.get('type') == 'function_call':
                return [NormalizedEvent('ToolCallDone', {'id': item.get('call_id'), 'name': item.get('name'), 'arguments': item.get('arguments', '{}'), 'index': event.get('output_index')})]
            return [NormalizedEvent('Opaque', {'raw': item})] if item.get('type') == 'reasoning' else []
        if kind in ('response.completed', 'response.incomplete'):
            response = event.get('response') or {}
            usage = response.get('usage') or {}
            reason = ((response.get('incomplete_details') or {}).get('reason') or 'end') if kind == 'response.incomplete' else 'end'
            return [NormalizedEvent('Usage', {'input_tokens': usage.get('input_tokens', 0), 'output_tokens': usage.get('output_tokens', 0), 'cached_input_tokens': (usage.get('input_tokens_details') or {}).get('cached_tokens', 0)}), NormalizedEvent('Stop', {'reason': reason})]
        return []

    async def stream(self, client, body: dict):
        """Normalize Responses SDK events with relay optional-parameter retry.

        Each unsupported optional field may be removed once; never retry after
        any output has been delivered (avoids duplicated text/tool calls).
        """
        assembler = ToolCallAssembler()
        options = dict(body)
        removed: set[str] = set()
        while True:
            emitted = False
            try:
                # The managed responses.stream() helper enforces response.created
                # as the first event. Compatible relays can emit nonstandard
                # metadata (e.g. codex.rate_limits) ahead of response.created;
                # the SDK then raises before actual answer text is available.
                # The raw create(stream=True) iterator tolerates these events.
                streaming = await client.responses.create(**{**options, 'stream': True})
                async with aclosing(streaming):
                    async for event in streaming:
                        event_dict = event.model_dump(exclude_none=True) if hasattr(event, 'model_dump') else event
                        if event_dict.get('type') == 'codex.rate_limits':
                            continue
                        for normalized in assembler.accept(self.parse_event(event_dict)):
                            emitted = True
                            yield normalized
                return
            except Exception as exc:
                if emitted:
                    raise
                response = getattr(exc, 'response', None)
                code = getattr(exc, 'status_code', None) or getattr(response, 'status_code', None)
                message = str(exc).lower()
                if code == 400:
                    try:
                        details = response.json() if response is not None else {}
                        message += ' ' + str(details).lower()
                    except Exception:
                        pass
                field = next((f for f in ('include', 'store') if f in options and f not in removed
                              and f in message and any(marker in message for marker in
                              ('unsupported', 'not supported', 'unknown', 'unexpected', 'invalid'))), None)
                if code != 400 or field is None:
                    raise
                observer = getattr(self, 'on_error', None)
                if observer is not None:
                    await observer(exc, options)
                removed.add(field)
                options.pop(field)
