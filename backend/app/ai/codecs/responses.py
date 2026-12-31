"""Stateless Responses codec: replay all output items, including encrypted reasoning."""
from __future__ import annotations
from contextlib import aclosing
from app.ai.protocols import RESPONSES
from app.ai.model_profile import ModelProfile, compute_budget
from app.ai.request_params import is_thinking_model, request_parameters, _learn_and_adjust, _unsupported_parameter
from app.ai.tool_compat import Endpoint, cached_rejections, key, remember_rejection
from app.utils.ai_errors import AIProviderResponseError
from .base import AssistantTurn, NormalizedEvent, ToolCallAssembler, same_wire, tool_choice_value
from .messages import multimodal_messages


class ResponsesCodec:
    protocol = RESPONSES

    def build_request(self, *, model: str, messages: list[dict], tools: list[dict],
                      profile: ModelProfile, tool_choice: str = 'auto', input_tokens: int = 0,
                      tool_tokens: int = 0, temperature: float | None = 0.7,
                      supported_optional: set[str] | None = None, base_url: Endpoint = '',
                      reasoning_effort: str | None = None) -> dict:
        choice = tool_choice_value(tool_choice)
        base_url = getattr(self, 'capability_scope', None) or base_url
        budget = compute_budget(profile, input_tokens=input_tokens, tool_tokens=tool_tokens)
        if budget.output_limit <= 0:
            raise ValueError('No output tokens fit in the model context')
        body = {'model': model, 'input': multimodal_messages(messages, profile, self.protocol), 'stream': True,
                **request_parameters(self.protocol, model, temperature, budget.output_limit, base_url=base_url, reasoning_effort=reasoning_effort)}
        optional = {'store', 'include'} if supported_optional is None else supported_optional
        if 'store' in optional:
            body['store'] = False
        if 'include' in optional:
            body['include'] = ['reasoning.encrypted_content']
        # Request live reasoning summaries for thinking models on Responses API
        # so the UI can stream thoughts while tools/answers are being planned.
        if (
            is_thinking_model(model)
            and reasoning_effort != 'none'
            and 'reasoning_summary' not in cached_rejections(key(self.protocol, base_url, model))
        ):
            reasoning_cfg = body.get('reasoning')
            if isinstance(reasoning_cfg, dict):
                body['reasoning'] = {**reasoning_cfg, 'summary': 'auto'}
            elif reasoning_cfg is None:
                body['reasoning'] = {'summary': 'auto'}
        # Optional fields must pass through the same learned compatibility filter
        # as generation parameters, not be appended after that filter.
        body = request_parameters(self.protocol, model, None, None,
                                  base_url=base_url, extra=body)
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
        if kind in ('response.reasoning_summary_text.delta', 'response.reasoning_text.delta'):
            delta = event.get('delta', '')
            return [NormalizedEvent('ThinkingDelta', {'text': delta})] if isinstance(delta, str) and delta else []
        if kind == 'response.reasoning_summary_part.done':
            return [NormalizedEvent('ThinkingDelta', {'text': '\n\n'})]
        if kind == 'response.output_item.added':
            item = event.get('item') or {}
            if item.get('type') == 'function_call':
                return [NormalizedEvent('ToolCallStart', {'id': item.get('call_id') or item.get('id'), 'name': item.get('name'), 'index': event.get('output_index'),
                                                        **({'arguments': item['arguments']} if item.get('arguments') else {})})]
            # Reasoning is incomplete here; replay only output_item.done.
        if kind == 'response.function_call_arguments.delta':
            return [NormalizedEvent('ToolCallArgsDelta', {'index': event.get('output_index'), 'fragment': event.get('delta', '')})]
        if kind == 'response.function_call_arguments.done' and event.get('arguments'):
            return [NormalizedEvent('ToolCallArgsDone', {
                'index': event.get('output_index'), 'id': event.get('call_id') or event.get('item_id'),
                'arguments': event['arguments']})]
        if kind == 'response.output_item.done':
            item = event.get('item') or {}
            if item.get('type') == 'function_call':
                return [NormalizedEvent('ToolCallDone', {'id': item.get('call_id') or item.get('id'), 'name': item.get('name'), 'index': event.get('output_index'),
                                                       **({'arguments': item['arguments']} if 'arguments' in item and item['arguments'] is not None else {})})]
            return [NormalizedEvent('Opaque', {'raw': item})] if item.get('type') == 'reasoning' else []
        if kind in ('response.completed', 'response.incomplete'):
            response = event.get('response') or {}
            usage = response.get('usage') or {}
            reason = ((response.get('incomplete_details') or {}).get('reason') or 'max_output_tokens') if kind == 'response.incomplete' else 'end'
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
                from app.ai.structured import structured_call_active
                if emitted or structured_call_active.get():
                    raise
                if (
                    isinstance(options.get('reasoning'), dict)
                    and 'summary' in options['reasoning']
                    and 'reasoning_summary' not in removed
                ):
                    resp = getattr(exc, 'response', None)
                    resp_text = ''
                    if resp is not None:
                        try:
                            resp_text = resp.text or ''
                        except Exception:
                            resp_text = ''
                    combined_err = f'{exc} {resp_text}'.lower()
                    if 'summary' in combined_err or 'reasoning' in combined_err:
                        from app.utils.ai_errors import classify_ai_failure
                        failure = classify_ai_failure(exc)
                        if not failure.configuration and not failure.retryable:
                            scope = getattr(self, 'capability_scope', None) or str(getattr(client, 'base_url', '') or '')
                            remember_rejection(key(self.protocol, scope, options['model']), 'reasoning_summary')
                            next_reasoning = {k: v for k, v in options['reasoning'].items() if k != 'summary'}
                            options = dict(options)
                            if next_reasoning:
                                options['reasoning'] = next_reasoning
                            else:
                                options.pop('reasoning', None)
                            removed.add('reasoning_summary')
                            continue
                field = _unsupported_parameter(exc, options)
                if field not in ('include', 'store', 'reasoning') or field in removed:
                    raise
                from app.utils.ai_errors import classify_ai_failure
                failure = classify_ai_failure(exc)
                if failure.configuration or failure.retryable:
                    raise
                scope = getattr(self, 'capability_scope', None) or str(getattr(client, 'base_url', '') or '')
                corrected = _learn_and_adjust(exc, self.protocol, options['model'], scope, options)
                if corrected is None:
                    raise
                observer = getattr(self, 'on_error', None)
                if observer is not None:
                    await observer(exc, options)
                removed.add(field)
                options = corrected
