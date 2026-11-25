"""S1 model capability resolution and safe context/output budgets.

Vendor observations may be loaded from the capability store; reactive
context compaction belongs to S3. Unknown vendor limits are not guessed.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from app.ai.model_catalog import lookup_model

DEFAULT_CONTEXT_WINDOW = 258_000
DEFAULT_MAX_OUTPUT = 128_000


@dataclass(frozen=True)
class ModelProfile:
    model: str
    base_url_hash: str
    context_window: int = DEFAULT_CONTEXT_WINDOW
    max_output: int = DEFAULT_MAX_OUTPUT
    supports_tools: bool | None = None
    supports_parallel_tools: bool | None = None
    supports_images: bool | None = None
    thinking: bool | None = None
    prompt_cache: str = 'auto'
    sources: dict[str, str] = field(default_factory=dict)
    model_window: int | None = None
    model_output: int | None = None


@dataclass(frozen=True)
class ContextBudget:
    effective_context: int
    compress_at: int
    compact_to: int
    output_limit: int
    safety_margin: int


def resolve_profile(
    base_url: str, model: str, *, user: dict[str, Any] | None = None,
    learned: dict[str, Any] | None = None,
    vendor: dict[str, Any] | None = None,
) -> ModelProfile:
    catalog = lookup_model(model)
    default: dict[str, Any] = {
        'context_window': catalog.context_window if catalog else DEFAULT_CONTEXT_WINDOW,
        'max_output': catalog.max_output if catalog else DEFAULT_MAX_OUTPUT,
        'thinking': catalog.thinking if catalog else None,
        'prompt_cache': catalog.prompt_cache if catalog else 'auto',
    }
    sources: dict[str, str] = {key: ('catalog' if catalog else 'default') for key in default}
    vendor_window = (vendor or {}).get('context_window')
    learned_window = (learned or {}).get('context_window')
    vendor_output = (vendor or {}).get('max_output')
    learned_output = (learned or {}).get('max_output')
    # A user setting controls their requested budget, never enlarges a known
    # hard model limit supplied by the vendor or learned from a 400 response.
    hard_window = learned_window or vendor_window or (catalog.context_window if catalog else None)
    hard_output = learned_output or vendor_output or (catalog.max_output if catalog else None)
    for source_name, supplied in (('vendor', vendor), ('learned', learned), ('user', user)):
        for key, value in (supplied or {}).items():
            if key not in ModelProfile.__dataclass_fields__ or key in ('model', 'base_url_hash', 'sources', 'model_window', 'model_output') or value is None:
                continue
            if key in ('context_window', 'max_output') and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
                raise ValueError(f'Invalid {key}: expected positive integer')
            default[key] = value
            sources[key] = source_name
    identity = hashlib.sha256(base_url.strip().lower().rstrip('/').encode('utf-8')).hexdigest()
    return ModelProfile(model=model, base_url_hash=identity, sources=sources,
                        model_window=hard_window, model_output=hard_output, **default)


def compute_budget(profile: ModelProfile, *, configured_context: int | None = None,
                   configured_output: int | None = None, input_tokens: int = 0,
                   tool_tokens: int = 0) -> ContextBudget:
    if min(input_tokens, tool_tokens) < 0:
        raise ValueError('Token estimates cannot be negative')
    for name, value in (('configured_context', configured_context), ('configured_output', configured_output)):
        if value is not None and value <= 0:
            raise ValueError(f'{name} must be positive')
    requested_context = configured_context or (
        profile.context_window if profile.sources.get('context_window') == 'user'
        else DEFAULT_CONTEXT_WINDOW
    )
    if profile.sources.get('context_window') == 'user':
        requested_context = min(requested_context, profile.context_window)
    context = min(requested_context, profile.model_window or requested_context)
    margin = tool_tokens + max(1, (context * 2 + 99) // 100)
    requested_output = configured_output or (
        profile.max_output if profile.sources.get('max_output') == 'user'
        else DEFAULT_MAX_OUTPUT
    )
    if profile.sources.get('max_output') == 'user':
        requested_output = min(requested_output, profile.max_output)
    declared = max(0, min(requested_output, profile.model_output or requested_output,
                          context - input_tokens - margin))
    return ContextBudget(effective_context=context, compress_at=context * 80 // 100,
                         compact_to=context * 50 // 100, output_limit=declared,
                         safety_margin=margin)
