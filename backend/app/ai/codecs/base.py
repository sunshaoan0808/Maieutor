"""Common S1 turn representation; wire-only opaque data is never cross-model replayed."""
from __future__ import annotations
from dataclasses import dataclass, field
import json
from typing import Any


@dataclass
class AssistantTurn:
    protocol: str
    model: str
    text: str = ''
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    opaque: list[dict[str, Any]] = field(default_factory=list)
    raw: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class NormalizedEvent:
    type: str
    data: dict[str, Any]


def tool_choice_value(choice: str) -> str:
    if choice not in ('auto', 'none', 'required'):
        raise ValueError(f'Invalid tool choice: {choice}')
    return choice


def same_wire(turn: AssistantTurn, protocol: str, model: str) -> bool:
    return turn.protocol == protocol and turn.model == model


def _parse_tool_arguments(raw) -> tuple[dict, bool]:
    """Recover complete object payloads from common relay encoding defects."""
    if isinstance(raw, dict):
        return raw, False
    if not isinstance(raw, str) or not raw.strip():
        return {}, False
    try:
        parsed = json.loads(raw)
    except ValueError:
        decoder = json.JSONDecoder()
        objects = []
        pos = raw.find('{')
        while pos >= 0:
            try:
                value, _ = decoder.raw_decode(raw, pos)
            except ValueError:
                pos = raw.find('{', pos + 1)
                continue
            if isinstance(value, dict):
                objects.append(value)
            pos = raw.find('{', pos + 1)
        if objects:
            return next((obj for obj in reversed(objects) if obj), objects[0]), False
        return {}, True
    if isinstance(parsed, dict):
        return parsed, False
    if isinstance(parsed, str):
        try:
            inner = json.loads(parsed)
            if isinstance(inner, dict):
                return inner, False
        except ValueError:
            pass
    return {}, True


def _has_arguments(value) -> bool:
    return ((isinstance(value, dict) and bool(value))
            or (isinstance(value, str) and value.strip() not in ('', '{}')))


class ToolCallAssembler:
    """Accumulate sparse stream deltas and emit exactly one completed call."""

    def __init__(self):
        self.calls: dict[int, dict[str, Any]] = {}

    def accept(self, events: list[NormalizedEvent]) -> list[NormalizedEvent]:
        emitted: list[NormalizedEvent] = []
        for event in events:
            if event.type == 'ToolCallStart':
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                state['id'] = event.data.get('id') or state['id']
                state['name'] = event.data.get('name') or state['name']
                if event.data.get('arguments'):
                    state['initial_arguments'] = event.data['arguments']
            elif event.type == 'ToolCallArgsDelta':
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                fragment = str(event.data.get('fragment') or '')
                state['arguments'] += fragment
                if fragment:
                    emitted.append(NormalizedEvent('ToolCallArgsDelta', {
                        'id': state['id'], 'index': key, 'fragment': fragment,
                    }))
            elif event.type == 'ToolCallArgsDone':
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                state['id'] = state['id'] or event.data.get('id')
                state['done_arguments'] = event.data.get('arguments')
            elif event.type == 'ToolCallDone':
                # The Responses API returns the authoritative completed item.
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                for field in ('id', 'name'):
                    state[field] = event.data.get(field) or state[field]
                done_args = event.data.get('arguments')
                if _has_arguments(done_args):
                    state['done_arguments'] = done_args
                elif not state['arguments'] and not _has_arguments(state.get('done_arguments')):
                    state['done_arguments'] = state.get('initial_arguments') or done_args or '{}'
                emitted.extend(self._finish(key))
            elif event.type == 'Stop':
                for index in list(self.calls):
                    emitted.extend(self._finish(index))
                emitted.append(event)
            else:
                emitted.append(event)
        return emitted

    def _finish(self, index: int) -> list[NormalizedEvent]:
        state = self.calls.pop(index, None)
        if not state or not state.get('name') or not state.get('id'):
            return []
        raw = (state.get('done_arguments') if _has_arguments(state.get('done_arguments'))
               else state['arguments'] or state.get('initial_arguments') or state.get('done_arguments') or '{}')
        arguments, parse_error = _parse_tool_arguments(raw)
        return [NormalizedEvent('ToolCallDone', {'id': state['id'], 'name': state['name'],
                                                'arguments': arguments,
                                                **({'arguments_parse_error': True,
                                                    'raw_arguments_preview': raw[:200] if isinstance(raw, str) else ''}
                                                   if parse_error else {})})]
