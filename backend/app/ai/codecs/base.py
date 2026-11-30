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
            elif event.type == 'ToolCallArgsDelta':
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                fragment = str(event.data.get('fragment') or '')
                state['arguments'] += fragment
                if fragment:
                    emitted.append(NormalizedEvent('ToolCallArgsDelta', {
                        'id': state['id'], 'index': key, 'fragment': fragment,
                    }))
            elif event.type == 'ToolCallDone':
                # The Responses API returns the authoritative completed item.
                key = event.data.get('index', 0) or 0
                state = self.calls.setdefault(key, {'id': None, 'name': None, 'arguments': ''})
                state.update({k: event.data[k] for k in ('id', 'name', 'arguments') if k in event.data})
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
        raw = state['arguments']
        parse_error = False
        try:
            arguments = json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
        except (TypeError, ValueError):
            arguments = {}
            parse_error = True
        if not isinstance(arguments, dict):
            arguments = {}
            parse_error = True
        return [NormalizedEvent('ToolCallDone', {'id': state['id'], 'name': state['name'],
                                                'arguments': arguments,
                                                **({'arguments_parse_error': True} if parse_error else {})})]
