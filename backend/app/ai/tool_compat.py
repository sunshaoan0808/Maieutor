"""Bounded process-local tool compatibility cache for OpenAI-compatible relays."""
from collections import OrderedDict

_TOOL_UNSUPPORTED: OrderedDict[tuple[str, str, str], bool] = OrderedDict()
_MAX_TOOL_COMPAT_ENTRIES = 1024


def key(protocol: str, base_url: str, model: str) -> tuple[str, str, str]:
    return (protocol.strip().lower(), (base_url or "").strip().lower().rstrip("/"), (model or "").strip().lower())


def tool_available(protocol: str, base_url: str, model: str) -> bool:
    return key(protocol, base_url, model) not in _TOOL_UNSUPPORTED


def remember_tool_unsupported(protocol: str, base_url: str, model: str) -> None:
    item = key(protocol, base_url, model)
    _TOOL_UNSUPPORTED[item] = True
    _TOOL_UNSUPPORTED.move_to_end(item)
    if len(_TOOL_UNSUPPORTED) > _MAX_TOOL_COMPAT_ENTRIES:
        _TOOL_UNSUPPORTED.popitem(last=False)
