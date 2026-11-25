"""Bounded process-local tool compatibility cache for OpenAI-compatible relays."""
from collections import OrderedDict

_TOOL_UNSUPPORTED: OrderedDict[tuple[str, str, str], bool] = OrderedDict()
_MAX_TOOL_COMPAT_ENTRIES = 1024


def key(protocol: str, base_url: str, model: str) -> tuple[str, str, str]:
    return (protocol.strip().lower(), (base_url or "").strip().lower().rstrip("/"), (model or "").strip().lower())


def is_tool_unsupported_error(exc: Exception) -> bool:
    """A 400 that explicitly rejects the tools/tool_choice capability."""
    response = getattr(exc, 'response', None)
    status = getattr(exc, 'status_code', None) or getattr(response, 'status_code', None)
    if status != 400:
        return False
    detail = str(exc)
    if response is not None:
        try:
            data = response.json()
            error = data.get('error', data) if isinstance(data, dict) else data
            detail = str(error.get('message', error)) if isinstance(error, dict) else str(error)
        except (ValueError, TypeError, AttributeError):
            pass
    lowered = detail.lower()
    return any(term in lowered for term in ('tools', 'tool_choice', 'function calling', 'function_calling')) and any(
        marker in lowered for marker in (
            'not supported', 'unsupported', 'does not support', 'unknown',
            'invalid parameter', 'unrecognized', 'not available', 'not permitted',
        )
    )


def tool_available(protocol: str, base_url: str, model: str) -> bool:
    return key(protocol, base_url, model) not in _TOOL_UNSUPPORTED


def remember_tool_unsupported(protocol: str, base_url: str, model: str) -> None:
    item = key(protocol, base_url, model)
    _TOOL_UNSUPPORTED[item] = True
    _TOOL_UNSUPPORTED.move_to_end(item)
    if len(_TOOL_UNSUPPORTED) > _MAX_TOOL_COMPAT_ENTRIES:
        _TOOL_UNSUPPORTED.popitem(last=False)
