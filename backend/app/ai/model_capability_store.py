"""Endpoint profile metadata and separately owned, expiring negative observations."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.capability_errors import PARAMETERS, error_message, error_records
from app.ai.model_profile import resolve_profile, ModelProfile
from app.ai.tool_compat import (
    CapabilityScope, REJECTION_TTL, clear_cached_rejections, key, replace_cached_rejections,
)
from app.models.ai_model_capability import AIModelCapability, AIModelCapabilityRejection
from app.utils.dialect import conflict_insert
from app.utils.utc import utc_now_db

CAPABILITY_FIELDS = ('context_window', 'max_output', 'supports_tools',
                     'supports_parallel_tools', 'supports_images', 'thinking', 'prompt_cache')
REJECTION_FIELDS = frozenset(('tools', *PARAMETERS))


def _owner(scope: CapabilityScope) -> dict:
    if scope.user_id is None or scope.provider_id is None:
        raise ValueError('A saved connection is required for persistent observations')
    return dict(user_id=scope.user_id, provider_id=scope.provider_id, base_url_hash=scope.base_url_hash)


async def persist_rejection(db: AsyncSession, scope: CapabilityScope, protocol: str,
                            model: str, capability: str, *, expires_at: datetime | None = None) -> None:
    """One atomic upsert per rejected field. The caller owns the transaction."""
    if capability not in REJECTION_FIELDS:
        raise ValueError('Unknown model capability rejection')
    identity = dict(**_owner(scope), protocol=protocol, model=model.strip(), capability=capability)
    expiry = expires_at or utc_now_db() + REJECTION_TTL
    stmt = conflict_insert(db, AIModelCapabilityRejection).values(**identity, expires_at=expiry)
    await db.execute(stmt.on_conflict_do_update(index_elements=list(identity), set_={'expires_at': expiry}))


async def restore_rejections(db: AsyncSession, scope: CapabilityScope, protocol: str, model: str) -> set[str]:
    """Reconcile with the database on creation, including resets from another worker."""
    row = AIModelCapabilityRejection
    item = key(protocol, scope, model)
    rows = await db.execute(select(row.capability, row.expires_at).filter_by(
        **_owner(scope), protocol=protocol, model=model.strip(),
    ).where(row.expires_at > utc_now_db()))
    live = {cap: expiry for cap, expiry in rows if cap in REJECTION_FIELDS}
    replace_cached_rejections(item, live)
    return set(live)


async def clear_rejections(db: AsyncSession, scope: CapabilityScope, *, protocol: str | None = None,
                           model: str | None = None, capability: str | None = None) -> None:
    """Forget observations so the next real request can re-test the feature."""
    if capability is not None and capability not in REJECTION_FIELDS:
        raise ValueError('Unknown model capability rejection')
    filters = _owner(scope)
    filters.update({k: v for k, v in dict(protocol=protocol, model=model, capability=capability).items()
                    if v is not None})
    await db.execute(delete(AIModelCapabilityRejection).filter_by(**filters))
    clear_cached_rejections(scope, protocol=protocol, model=model, capability=capability)


def _identity(base_url: str, model: str) -> tuple[str, str]:
    from hashlib import sha256
    return (sha256(base_url.strip().lower().rstrip('/').encode()).hexdigest(), model)


async def get_learned(db: AsyncSession, base_url: str, model: str) -> dict[str, Any]:
    row = await db.get(AIModelCapability, _identity(base_url, model))
    if row is None:
        return {}
    return {key: getattr(row, key) for key in CAPABILITY_FIELDS if getattr(row, key) is not None}


async def read_profile(db: AsyncSession, base_url: str, model: str, *,
                       user: dict[str, Any] | None = None,
                       vendor: dict[str, Any] | None = None,
                       scope: CapabilityScope | None = None,
                       protocol: str | None = None) -> ModelProfile:
    learned = await get_learned(db, base_url, model)
    if scope is not None:
        # Preserve vendor limits and the historic unscoped API, but never let
        # a legacy false flag silently disable a user's tools on another wire.
        for name in ('supports_tools', 'supports_parallel_tools'):
            if learned.get(name) is False:
                del learned[name]
        if protocol and 'tools' in await restore_rejections(db, scope, protocol, model):
            learned['supports_tools'] = False
    return resolve_profile(base_url, model, user=user, vendor=vendor, learned=learned)


async def persist_observations(db: AsyncSession, base_url: str, model: str,
                               observations: dict[str, Any], *,
                               source: str = 'learned') -> None:
    """Update verified observations only. Caller owns transaction/commit."""
    identity = _identity(base_url, model)
    row = await db.get(AIModelCapability, identity)
    if row is None:
        row = AIModelCapability(base_url_hash=identity[0], model=identity[1])
        db.add(row)
    for key, value in observations.items():
        if key not in CAPABILITY_FIELDS:
            raise ValueError(f'Unknown model capability: {key}')
        if key in ('context_window', 'max_output') and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
            raise ValueError(f'Invalid capability limit: {key}')
        if key in ('supports_tools', 'supports_parallel_tools', 'supports_images', 'thinking') and not isinstance(value, bool):
            raise ValueError(f'Invalid boolean capability: {key}')
        if key == 'prompt_cache' and value not in ('anthropic', 'auto', 'none'):
            raise ValueError('Invalid prompt_cache')
        setattr(row, key, value)
    sources = json.loads(row.sources or '{}')
    sources.update({key: source for key in observations})
    row.sources = json.dumps(sources, sort_keys=True)
    await db.flush()


async def remember_unsupported_parameter(db: AsyncSession, base_url: str,
                                          model: str, parameter: str) -> None:
    """Retain rejection across process restarts without exposing credentials."""
    identity = _identity(base_url, model)
    row = await db.get(AIModelCapability, identity)
    if row is None:
        row = AIModelCapability(base_url_hash=identity[0], model=identity[1])
        db.add(row)
    parameters = set(json.loads(row.unsupported_parameters or '[]'))
    if parameter not in PARAMETERS:
        raise ValueError('Unsupported learnable parameter')
    parameters.add(parameter)
    row.unsupported_parameters = json.dumps(sorted(parameters))
    await db.flush()


def classify_capability_error(exc: Exception) -> dict[str, Any]:
    """Extract only numeric limits actually stated by an upstream 400/422 error.

    Ambiguous errors return no observation rather than poisoning the profile.
    This is intentionally side-effect free so callers can safely test it.
    """
    import re
    messages = {error_message(item) for item in error_records(exc)} - {''}
    if len(messages) != 1:
        return {}
    lower = messages.pop()
    digits = r'([1-9][0-9,]{2,8})'
    # Prefer the *supported* limit, never the (often larger) requested value.
    patterns = (
        r'valid\s+range\s+of\s+max_\w+\s+is\s*\[\s*\d+\s*,\s*' + digits + r'\s*\]',
        r'supports?\s+at\s+most\s+' + digits + r'\s+(?:completion|output|input)\s+tokens?',
        r'>\s*' + digits + r'\s*,\s*which\s+is\s+the\s+maximum\s+allowed',
        r'maximum\s+context\s+length\s+is\s+' + digits + r'\s+tokens?',
        r'(?:max(?:imum)?|limit|supports?\s+up\s+to|up\s+to)\s*(?:of\s+)?' + digits,
        r'max(?:imum)?\s+(?:is|allowed|supported)\s*[:=]?\s*' + digits,
    )
    maximum = next((m for pattern in patterns if (m := re.search(pattern, lower))), None)
    if maximum is None:
        return {}
    limit = int(maximum.group(1).replace(',', ''))
    if not 512 <= limit <= 2_000_000:
        return {}
    # Context errors must take priority when an error mentions both requested
    # max_tokens and the model's maximum *context* length.
    if any(mark in lower for mark in ('maximum context length', 'context window', 'context length', 'context_length', 'input tokens')):
        return {'context_window': limit}
    if any(mark in lower for mark in ('max_output_tokens', 'max_completion_tokens', 'max_tokens', 'output tokens', 'completion tokens')):
        return {'max_output': limit}
    return {}


async def persist_error_observation(db: AsyncSession, base_url: str, model: str,
                                    exc: Exception) -> dict[str, Any]:
    observation = classify_capability_error(exc)
    if observation:
        await persist_observations(db, base_url, model, observation)
    return observation
