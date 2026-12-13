"""Helpers for loading and normalizing web search settings."""
from __future__ import annotations

import json
import re
from typing import Any, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.utc import to_utc_iso
from app.models.search_settings import AISearchSettings
from app.utils.secret_crypto import decrypt_secret, encrypt_secret


SEARCH_MODES = {"auto", "tavily", "provider_hosted", "grok_summary", "local_fallback", "app_search"}
SEARCH_PROVIDERS = {"auto", "random", "exa", "firecrawl", "parallel", "tinyfish", "tavily", "ddgs", "local_fallback"}
SEARCH_KEY_PROVIDERS: tuple[str, ...] = ("tavily", "exa", "firecrawl", "parallel", "tinyfish")
_KEY_SPLIT_RE = re.compile(r"[\r\n,;，；]+")


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def parse_api_key_list(raw: str | Sequence[str] | None) -> list[str]:
    """Parse one or more API keys from multiline/comma-separated text or a list, preserving order."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        tokens = _KEY_SPLIT_RE.split(raw)
    elif isinstance(raw, Sequence):
        for item in raw:
            if isinstance(item, str):
                tokens.extend(_KEY_SPLIT_RE.split(item))
    deduped: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        cleaned = token.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            deduped.append(cleaned)
    return deduped


def normalize_provider_api_keys(raw_map: Any, *, legacy_tavily_raw: Any = None) -> dict[str, list[str]]:
    """Build a normalized provider -> [key1, key2, ...] dictionary."""
    result: dict[str, list[str]] = {}
    if isinstance(raw_map, dict):
        for provider_id in SEARCH_KEY_PROVIDERS:
            if provider_id in raw_map:
                keys = parse_api_key_list(raw_map.get(provider_id))
                if keys:
                    result[provider_id] = keys
    if legacy_tavily_raw is not None and "tavily" not in result:
        legacy_keys = parse_api_key_list(legacy_tavily_raw)
        if legacy_keys:
            result["tavily"] = legacy_keys
    return result


def decode_provider_api_keys(raw_decrypted: str | None) -> dict[str, list[str]]:
    """Decode stored encrypted search API keys (supports both legacy single key and v2 multi-provider JSON)."""
    text = (raw_decrypted or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            payload = json.loads(text)
            if isinstance(payload, dict) and payload.get("v") == 2 and isinstance(payload.get("keys"), dict):
                return normalize_provider_api_keys(payload["keys"])
        except ValueError:
            pass
    keys = parse_api_key_list(text)
    return {"tavily": keys} if keys else {}


def encode_provider_api_keys(provider_keys: dict[str, list[str]]) -> str:
    """Encode multi-provider rotating keys into the encrypted text column."""
    cleaned = normalize_provider_api_keys(provider_keys)
    if not cleaned:
        return ""
    if list(cleaned.keys()) == ["tavily"] and len(cleaned["tavily"]) == 1:
        return cleaned["tavily"][0]
    return json.dumps({"v": 2, "keys": cleaned}, ensure_ascii=False)


def default_search_settings() -> dict[str, Any]:
    return {
        "enabled": False,  # Legacy: Tavily availability, not the coach master switch.
        "coach_web_search_enabled": True,
        "default_mode": "auto",
        "provider": "auto",
        "tavily_api_key": "",
        "tavily_api_key_masked": "",
        "provider_api_keys": {},
        "provider_api_keys_masked": {},
        "tavily_search_depth": "advanced",
        "tavily_max_results": 8,
        "tavily_chunks_per_source": 3,
        "tavily_include_answer": False,
        "tavily_include_raw_content": False,
        "timeout_seconds": 12.0,
        "fallback_enabled": True,
        "updated_at": None,
    }


def mask_search_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return key[:3] + "****" + key[-4:]


def mask_search_key_list(keys: Sequence[str]) -> list[str]:
    return [mask_search_key(k) for k in keys if k]


def format_masked_summary(keys: Sequence[str]) -> str:
    masked = mask_search_key_list(keys)
    if not masked:
        return ""
    if len(masked) == 1:
        return masked[0]
    return f"{masked[0]} (+{len(masked) - 1})"


def normalize_search_settings(data: dict[str, Any]) -> dict[str, Any]:
    base = default_search_settings()
    merged = {**base, **(data or {})}
    mode = str(merged.get("default_mode") or "auto").strip()
    provider = str(merged.get("provider") or "auto").strip()
    if mode not in SEARCH_MODES:
        mode = "auto"
    if provider not in SEARCH_PROVIDERS:
        provider = "auto"
    depth = str(merged.get("tavily_search_depth") or "advanced").strip().lower()
    if depth not in {"basic", "advanced"}:
        depth = "advanced"

    raw_provider_keys = merged.get("provider_api_keys")
    raw_tavily_key = merged.get("tavily_api_key")
    if isinstance(raw_provider_keys, dict) and raw_provider_keys:
        provider_keys = normalize_provider_api_keys(raw_provider_keys)
        if "tavily" not in raw_provider_keys and raw_tavily_key:
            tavily_from_legacy = parse_api_key_list(raw_tavily_key)
            if tavily_from_legacy:
                provider_keys["tavily"] = tavily_from_legacy
    else:
        provider_keys = decode_provider_api_keys(str(raw_tavily_key or ""))

    tavily_keys = provider_keys.get("tavily", [])
    tavily_joined = "\n".join(tavily_keys)
    provider_keys_masked = {
        pid: mask_search_key_list(keys)
        for pid, keys in provider_keys.items()
        if keys
    }
    return {
        **base,
        **merged,
        "enabled": bool(merged.get("enabled") or tavily_keys),
        "coach_web_search_enabled": bool(merged.get("coach_web_search_enabled", True)),
        "default_mode": mode,
        "provider": provider,
        "tavily_api_key": tavily_joined,
        "tavily_api_key_masked": format_masked_summary(tavily_keys),
        "provider_api_keys": provider_keys,
        "provider_api_keys_masked": provider_keys_masked,
        "tavily_search_depth": depth,
        "tavily_max_results": _clamp_int(merged.get("tavily_max_results"), 8, 1, 10),
        "tavily_chunks_per_source": _clamp_int(merged.get("tavily_chunks_per_source"), 3, 1, 5),
        "tavily_include_answer": bool(merged.get("tavily_include_answer")),
        "tavily_include_raw_content": bool(merged.get("tavily_include_raw_content")),
        "timeout_seconds": _clamp_float(merged.get("timeout_seconds"), 12.0, 2.0, 30.0),
        "fallback_enabled": bool(merged.get("fallback_enabled", True)),
    }


def search_settings_for_request(
    settings: dict[str, Any] | None, *, mode: str | None = None, provider_name: str | None = None,
) -> dict[str, Any]:
    """Apply this request's explicit search choice to a private settings copy."""
    result = dict(settings) if settings is not None else default_search_settings()
    selected_mode = str(mode or "auto").strip()
    if selected_mode not in SEARCH_MODES or selected_mode == "auto":
        selected_mode = result.get("default_mode", "auto")
    result["default_mode"] = selected_mode
    if selected_mode in {"tavily", "local_fallback"}:
        result["provider"] = selected_mode
    elif selected_mode in {"auto", "app_search"} and provider_name in SEARCH_PROVIDERS:
        result["provider"] = provider_name
    return result


def search_settings_to_dict(row: AISearchSettings | None, *, include_secret: bool = True) -> dict[str, Any]:
    if not row:
        return default_search_settings()
    decrypted = decrypt_secret(row.tavily_api_key) if include_secret else ""
    provider_keys = decode_provider_api_keys(decrypted) if include_secret else {}
    return normalize_search_settings(
        {
            "enabled": row.enabled,
            "coach_web_search_enabled": row.coach_web_search_enabled,
            "default_mode": row.default_mode,
            "provider": row.provider,
            "tavily_api_key": "\n".join(provider_keys.get("tavily", [])),
            "provider_api_keys": provider_keys,
            "tavily_search_depth": row.tavily_search_depth,
            "tavily_max_results": row.tavily_max_results,
            "tavily_chunks_per_source": row.tavily_chunks_per_source,
            "tavily_include_answer": row.tavily_include_answer,
            "tavily_include_raw_content": row.tavily_include_raw_content,
            "timeout_seconds": row.timeout_seconds,
            "fallback_enabled": row.fallback_enabled,
            "updated_at": to_utc_iso(row.updated_at) if row.updated_at else None,
        }
    )


async def get_or_create_search_settings(db: AsyncSession, user_id: int) -> AISearchSettings:
    result = await db.execute(select(AISearchSettings).where(AISearchSettings.user_id == user_id))
    row = result.scalar_one_or_none()
    if row:
        return row

    defaults = default_search_settings()
    row = AISearchSettings(
        user_id=user_id,
        enabled=defaults["enabled"],
        coach_web_search_enabled=defaults["coach_web_search_enabled"],
        default_mode=defaults["default_mode"],
        provider=defaults["provider"],
        tavily_api_key="",
        tavily_search_depth=defaults["tavily_search_depth"],
        tavily_max_results=defaults["tavily_max_results"],
        tavily_chunks_per_source=defaults["tavily_chunks_per_source"],
        tavily_include_answer=defaults["tavily_include_answer"],
        tavily_include_raw_content=defaults["tavily_include_raw_content"],
        timeout_seconds=defaults["timeout_seconds"],
        fallback_enabled=defaults["fallback_enabled"],
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_search_settings_dict(db: AsyncSession, user_id: int) -> dict[str, Any]:
    row = await get_or_create_search_settings(db, user_id)
    return search_settings_to_dict(row)


async def update_search_settings(db: AsyncSession, user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    row = await get_or_create_search_settings(db, user_id)
    current = search_settings_to_dict(row)
    merged_keys: dict[str, list[str]] = {
        pid: list(keys) for pid, keys in (current.get("provider_api_keys") or {}).items()
    }
    keys_changed = False

    if "tavily_api_key" in patch and patch["tavily_api_key"] is not None:
        keys_changed = True
        parsed_tavily = parse_api_key_list(patch["tavily_api_key"])
        if parsed_tavily:
            merged_keys["tavily"] = parsed_tavily
        else:
            merged_keys.pop("tavily", None)

    if "provider_api_keys" in patch and isinstance(patch["provider_api_keys"], dict):
        keys_changed = True
        for provider_id, raw_val in patch["provider_api_keys"].items():
            if provider_id not in SEARCH_KEY_PROVIDERS or raw_val is None:
                continue
            parsed = parse_api_key_list(raw_val)
            if parsed:
                merged_keys[provider_id] = parsed
            else:
                merged_keys.pop(provider_id, None)

    effective_patch = {**current, **patch}
    if keys_changed:
        effective_patch["provider_api_keys"] = merged_keys
        effective_patch["tavily_api_key"] = "\n".join(merged_keys.get("tavily", []))
        if "enabled" not in patch:
            effective_patch["enabled"] = bool(merged_keys.get("tavily"))

    normalized_patch = normalize_search_settings(effective_patch)

    row.enabled = normalized_patch["enabled"]
    row.coach_web_search_enabled = normalized_patch["coach_web_search_enabled"]
    row.default_mode = normalized_patch["default_mode"]
    row.provider = normalized_patch["provider"]
    if keys_changed:
        row.tavily_api_key = encrypt_secret(encode_provider_api_keys(normalized_patch["provider_api_keys"]))
    row.tavily_search_depth = normalized_patch["tavily_search_depth"]
    row.tavily_max_results = normalized_patch["tavily_max_results"]
    row.tavily_chunks_per_source = normalized_patch["tavily_chunks_per_source"]
    row.tavily_include_answer = normalized_patch["tavily_include_answer"]
    row.tavily_include_raw_content = normalized_patch["tavily_include_raw_content"]
    row.timeout_seconds = normalized_patch["timeout_seconds"]
    row.fallback_enabled = normalized_patch["fallback_enabled"]
    await db.flush()
    await db.refresh(row)
    return search_settings_to_dict(row)
