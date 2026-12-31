"""Bounded, expiring tool and parameter compatibility for a single connection."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from threading import RLock
from typing import Any
from uuid import uuid4

from app.ai.capability_errors import rejected_capability
from app.utils.utc import utc_now_db


@dataclass(frozen=True)
class CapabilityScope:
    user_id: int | None
    provider_id: int | None
    base_url_hash: str

    @classmethod
    def saved(cls, user_id: int, provider_id: int, base_url: str) -> CapabilityScope:
        # Endpoint paths and model IDs can be case-sensitive. Never key by API key.
        digest = sha256((base_url or '').strip().rstrip('/').encode()).hexdigest()
        return cls(user_id, provider_id, digest)

    @classmethod
    def temporary(cls) -> CapabilityScope:
        # Unsaved probes must neither inherit nor seed another connection's cache.
        return cls(None, None, uuid4().hex)


Endpoint = str | CapabilityScope
CacheKey = tuple[str, CapabilityScope, str]
_TOOL_UNSUPPORTED: OrderedDict[CacheKey, dict[str, datetime]] = OrderedDict()
_PARAM_UNSUPPORTED: OrderedDict[CacheKey, dict[str, datetime]] = OrderedDict()
_MAX_TOOL_COMPAT_ENTRIES = 1024
_LOCK = RLock()
REJECTION_TTL = timedelta(hours=24)


def capability_scope(provider: Any) -> Endpoint:
    return getattr(provider, 'capability_scope', None) or getattr(provider, 'base_url', '') or ''


def key(protocol: str, base_url: Endpoint, model: str) -> CacheKey:
    if isinstance(base_url, CapabilityScope):
        scope = base_url
    else:
        # Backward-compatible direct adapter calls have no saved connection.
        scope = CapabilityScope(None, None, sha256((base_url or '').strip().rstrip('/').encode()).hexdigest())
    return protocol.strip().lower(), scope, (model or '').strip()


def _cache(capability: str):
    return _TOOL_UNSUPPORTED if capability == 'tools' else _PARAM_UNSUPPORTED


def remember_rejection(item: CacheKey, capability: str, expires_at: datetime | None = None) -> datetime:
    cache = _cache(capability)
    with _LOCK:
        entry = cache.setdefault(item, {})
        if expires_at is None:
            # The observer and the one-shot retry may see the same rejection.
            # Both layers must use its original expiry, even after a slow write.
            now = utc_now_db()
            if capability in entry and entry[capability] > now:
                return entry[capability]
            expires_at = now + REJECTION_TTL
        entry[capability] = expires_at
        cache.move_to_end(item)
        if len(cache) > _MAX_TOOL_COMPAT_ENTRIES:
            cache.popitem(last=False)
    return expires_at


def cached_rejections(item: CacheKey, *, tools: bool = False) -> set[str]:
    cache = _TOOL_UNSUPPORTED if tools else _PARAM_UNSUPPORTED
    with _LOCK:
        if item not in cache:
            return set()
        now = utc_now_db()
        live = {name: end for name, end in cache[item].items() if end > now}
        if live:
            cache[item] = live
        else:
            del cache[item]
        return set(live)


def replace_cached_rejections(item: CacheKey, live: dict[str, datetime]) -> None:
    """Install one authoritative DB snapshot atomically, without extending TTLs."""
    with _LOCK:
        _TOOL_UNSUPPORTED.pop(item, None)
        _PARAM_UNSUPPORTED.pop(item, None)
        for capability, expiry in live.items():
            remember_rejection(item, capability, expires_at=expiry)


def clear_cached_rejections(scope: CapabilityScope, *, protocol: str | None = None,
                            model: str | None = None, capability: str | None = None) -> None:
    """Clear one capability/model, or all models for an edited connection."""
    with _LOCK:
        for cache in (_TOOL_UNSUPPORTED, _PARAM_UNSUPPORTED):
            for item in list(cache):
                api, owner, name = item
                if owner != scope or (protocol and api != protocol) or (model and model != name):
                    continue
                if capability:
                    cache[item].pop(capability, None)
                if not capability or not cache[item]:
                    del cache[item]


def is_tool_unsupported_error(exc: Exception) -> bool:
    return rejected_capability(exc) == 'tools'


def tool_available(protocol: str, base_url: Endpoint, model: str) -> bool:
    return not cached_rejections(key(protocol, base_url, model), tools=True)


def provider_tools_available(provider: Any) -> bool:
    return tool_available(provider.api_protocol, capability_scope(provider), provider.model)


def remember_tool_unsupported(protocol: str, base_url: Endpoint, model: str) -> None:
    remember_rejection(key(protocol, base_url, model), 'tools')


async def remember_provider_tool_unsupported(provider: Any, exc: Exception) -> None:
    if not is_tool_unsupported_error(exc):
        return
    remember_tool_unsupported(provider.api_protocol, capability_scope(provider), provider.model)
    observer = getattr(provider, '_on_tool_unsupported', None)
    if observer is not None:
        await observer()
