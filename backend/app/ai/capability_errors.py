"""Classify explicit capability rejections, never echoed inputs or bad values."""
from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from app.utils.ai_errors import classify_ai_failure


PARAMETERS = (
    'max_completion_tokens', 'max_output_tokens', 'max_tokens', 'temperature',
    'top_p', 'top_k', 'store', 'include', 'reasoning_effort', 'reasoning',
    'thinking', 'thinking_config', 'tool_choice', 'parallel_tool_calls',
)
_ALIASES = {name: name for name in (*PARAMETERS, 'tools')}
_ALIASES.update({name.replace('_', ''): name for name in PARAMETERS})
_ALIASES.update({
    'thinkingbudget': 'thinking_config', 'thinking_budget': 'thinking_config',
    'tool_calling': 'tools', 'tool_calls': 'tools', 'tool_use': 'tools',
    'function_calling': 'tools', 'function_calls': 'tools',
    '并行工具调用': 'parallel_tool_calls', '工具选择': 'tool_choice',
    '工具调用': 'tools', '函数调用': 'tools', '调用工具': 'tools', '工具': 'tools',
})
_NAMES = '|'.join(re.escape(k).replace('_', r'[ _-]') for k in sorted(_ALIASES, key=len, reverse=True))
_FIELD = rf'(?<![a-z0-9_.])({_NAMES})(?![a-z0-9_\[]|\.[a-z0-9_]|选择|并行|描述|配置)'
_QUOTES = r'''[\s'"`“”‘’:：]*'''
_REJECT = (
    r"unsupported|not (?:supported|allowed|permitted|recognized|available)|"
    r"(?:does not|doesn't|do not|cannot|does not currently) support|cannot be used|"
    r"(?:unknown|unrecognized|unexpected) (?:request )?(?:parameter|field|argument|name|keyword argument)(?: supplied)?|"
    r"不支持|不允许|未支持|无法识别|未知参数|未知字段|不被支持|不受支持"
)
_PREFIX = re.compile(
    rf'(?:{_REJECT})(?:\s*(?:the |的)?(?:parameter|field|argument|feature|参数|字段)|的)?{_QUOTES}{_FIELD}'
)
_SUFFIX = re.compile(
    rf'{_FIELD}{_QUOTES}(?:(?:parameter|field|argument|参数|字段|功能)\s*)?'
    rf'(?:(?:is|are|currently|is currently|are currently|暂时|暂|目前|尚|当前)\s*)?(?:{_REJECT})'
)
_REJECTION_CODES = {
    'unsupported', 'unsupported_parameter', 'unsupported_param', 'unsupported_field',
    'unsupported_feature', 'unknown_parameter', 'unknown_field', 'unrecognized_parameter',
    'unexpected_keyword_argument', 'extra_forbidden', 'value_error.extra', 'not_supported',
}
_BAD_VALUE = re.compile(
    r'(?:invalid|unsupported|unknown) (?:value|type|schema)|invalid (?:tool|function)|'
    r'tools(?:\[|\.\w)|(?:input_|json_)?schema\b|(?:参数值|取值|格式|类型|枚举|工具定义|工具名称)|'
    r'\b(?:when|while|together with|in combination with)\b|不支持同时|不能同时|'
    r'\bwith (?:stream(?:ing)?|tool_choice|parallel_tool_calls)\b|'
    r'(?:tools|function calling|tool calling) (?:config(?:uration)?|type|format|name|mode|definition)\b'
)


def _records(value: Any, depth: int = 0) -> Iterator[dict]:
    if depth > 5:
        return
    if isinstance(value, str):
        yield {'message': value}
    elif isinstance(value, list):
        for item in value[:16]:
            yield from _records(item, depth + 1)
    elif isinstance(value, dict):
        yield value
        for name in ('error', 'detail', 'errors', 'details', 'fieldViolations'):
            if name in value:
                yield from _records(value[name], depth + 1)


def error_records(exc: Exception) -> list[dict]:
    """Only inspect transport 400/422s. Exclude quota, auth and transient errors."""
    response = getattr(exc, 'response', None)
    status = getattr(response, 'status_code', None) or getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
    if status not in (400, 422):
        return []
    failure = classify_ai_failure(exc)
    if failure.configuration or failure.retryable:
        return []
    if response is not None:
        try:
            records = list(_records(response.json()))
            if records:
                return records
        except (ValueError, TypeError, AttributeError, RuntimeError):
            pass
    for name in ('body', 'details', 'detail'):
        records = list(_records(getattr(exc, name, None)))
        if records:
            return records
    try:
        text = getattr(response, 'text', '')
    except RuntimeError:  # unread HTTP stream
        text = ''
    return [{'message': text or getattr(exc, 'message', None) or str(exc),
             'param': getattr(exc, 'param', None), 'code': getattr(exc, 'code', None)}]


def error_message(item: dict) -> str:
    value = item.get('message') or item.get('msg') or item.get('description') or ''
    return value[:4096].casefold() if isinstance(value, str) else ''


def _canonical(field: str) -> str | None:
    return _ALIASES.get(field.strip().casefold().replace(' ', '_').replace('-', '_'))


def _rejected(item: dict) -> str | None:
    message = error_message(item)
    codes = {str(item.get(k, '')).casefold() for k in ('code', 'type', 'reason')}
    if codes & {'unsupported_value', 'invalid_value', 'invalid_type', 'invalid_function_parameters'}:
        return None
    if _BAD_VALUE.search(message):
        return None
    matches = {_canonical(m[1]) for pattern in (_PREFIX, _SUFFIX) for m in pattern.finditer(message)}
    param = item.get('param') or item.get('parameter') or item.get('field') or item.get('loc')
    if isinstance(param, (list, tuple)):
        param = '.'.join(map(str, param))
    if param:
        # A nested tool/schema error is not a rejection of the tools facility.
        path = str(param).casefold().removeprefix('body.').removeprefix('generationconfig.')
        field = _canonical(path)
        if not field or (matches and matches != {field}):
            return None
        if codes & _REJECTION_CODES or re.fullmatch(
            rf'(?:(?:this |该)?(?:parameter|field|参数|字段)\s*(?:is )?)?'
            rf'(?:{_REJECT})(?: parameter| field|该参数|该字段)?[.!。]?', message.strip(),
        ):
            return field
    else:
        field = None
    for code in codes:
        if code.startswith('unsupported_') or code.endswith('_not_supported'):
            named = _canonical(code.removeprefix('unsupported_').removesuffix('_not_supported'))
            if named and (not field or field == named):
                return named
    if len(matches) == 1:
        return matches.pop()
    return None


def rejected_capability(exc: Exception) -> str | None:
    fields = {field for item in error_records(exc) if (field := _rejected(item))}
    return fields.pop() if len(fields) == 1 else None
