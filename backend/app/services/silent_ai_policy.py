"""Shared guardrails for unattended background AI calls.

Provides:
1. Safe, granular failure classification (preserves known domain error codes
   without leaking prompts, model responses, or credentials).
2. Reasoning-aware output token headroom and low reasoning effort for short
   structured background prompts.
3. Consecutive-failure backoff per (user, agent) that automatically resets
   whenever the learner updates their active AI provider/model configuration.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import ipaddress
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.request_params import is_thinking_model
from app.ai.structured import IncompleteResponse, InvalidCandidate, structured_text_call
from app.config import settings
from app.models.account import SystemSetting
from app.models.agent import AgentJob
from app.models.ai_settings import AIProviderSetting
from app.utils.utc import to_db_utc

logger = logging.getLogger(__name__)

_SAFE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_HEADROOM_MODEL_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"qwen(?:[-_]?3(?:[.:_\-/\[\s]|$)|[-_]?4(?:[.:_\-/\[\s]|$))"
    r"|qwq(?:[.:_\-/\[\s]|$)"
    r"|glm[-_](?:4[._-]5(?![0-9])|5(?![0-9]))"
    r"|kimi[-_]k[23](?![0-9])"
    r")"
)
_LOCAL_HOSTS = frozenset({
    "localhost",
    "127.0.0.1",
    "::1",
    "0.0.0.0",
    "host.docker.internal",
    "localhost.localdomain",
})


def classify_silent_ai_failure(exc: Exception) -> tuple[str, str]:
    """Return ``(error_type, failure_code)`` safe for durable AgentJob.result."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return "TimeoutError", "TimeoutError"
    if isinstance(exc, IncompleteResponse):
        return "IncompleteResponse", "IncompleteResponse"
    if isinstance(exc, InvalidCandidate):
        return "InvalidCandidate", "InvalidCandidate"
    if isinstance(exc, json.JSONDecodeError):
        return "JSONDecodeError", "JSONDecodeError"
    err_type = type(exc).__name__
    if isinstance(exc, ValueError):
        raw = str(exc).strip()
        if _SAFE_CODE_RE.match(raw):
            return err_type, f"{err_type}:{raw}"
        if "json" in raw.lower():
            return err_type, "ValueError:invalid_json"
    return err_type, err_type


def _safe_str_attr(obj: Any, attr: str) -> str:
    val = getattr(obj, attr, None)
    return val if isinstance(val, str) else ""


def _needs_reasoning_headroom(provider: Any) -> bool:
    model = _safe_str_attr(provider, "model")
    protocol = _safe_str_attr(provider, "api_protocol").lower()
    if is_thinking_model(model):
        return True
    if protocol == "responses":
        return True
    lower = model.lower()
    if any(tok in lower for tok in ("reason", "think", "-r1", "_r1")):
        return True
    if _HEADROOM_MODEL_RE.search(lower):
        return True
    profile = getattr(provider, "model_profile", None)
    if profile is not None and (
        getattr(profile, "thinking", False) is True
        or getattr(profile, "reasoning", False) is True
    ):
        return True
    return False


def silent_output_budget(
    provider: Any,
    base_max_tokens: int,
    *,
    reasoning_max_tokens: int = 16384,
    use_full_provider_output: bool = False,
) -> tuple[int, str | None]:
    """Compute a user-first ``(max_output_tokens, reasoning_effort)`` pair for silent calls.

    Respects explicit user-configured and local provider output ceilings directly
    without artificially shrinking them, while still capping standard cloud defaults
    at the provider ceiling and giving generous headroom so JSON/reasoning outputs
    are not prematurely truncated.

    When ``use_full_provider_output=True`` (used by knowledge distillation), uses the
    provider's full configured/native ``max_output_tokens`` ceiling directly without
    applying an artificial 4096 intermediate cap.
    """
    model = _safe_str_attr(provider, "model")
    needs_headroom = _needs_reasoning_headroom(provider)
    profile = getattr(provider, "model_profile", None)
    sources = getattr(profile, "sources", None)
    user_configured_output = isinstance(sources, dict) and sources.get("max_output") == "user"
    raw_ceiling = getattr(provider, "max_output_tokens", None)
    ceiling = (
        raw_ceiling
        if isinstance(raw_ceiling, int) and not isinstance(raw_ceiling, bool) and raw_ceiling > 0
        else None
    )

    if use_full_provider_output:
        effective = (
            ceiling
            if ceiling is not None
            else max(int(base_max_tokens), int(reasoning_max_tokens), 16384)
        )
    elif ceiling is not None and (user_configured_output or is_local_provider(provider)):
        effective = ceiling
    else:
        desired = (
            max(int(base_max_tokens), int(reasoning_max_tokens))
            if needs_headroom
            else max(int(base_max_tokens), 4096)
        )
        effective = min(ceiling, desired) if ceiling is not None else desired

    configured_effort = str(getattr(settings, "SILENT_AI_REASONING_EFFORT", "") or "").strip().lower()
    if is_thinking_model(model):
        effort: str | None = (
            configured_effort if configured_effort in ("none", "low", "medium") else "low"
        )
    else:
        effort = None
    return effective, effort


def _clamp_output_to_physical_context(
    provider: Any,
    desired_output: int,
    *,
    system_prompt: str | None,
    messages: list[dict[str, Any]],
) -> int:
    """Prevent API HTTP 400 when ``input_tokens + max_output_tokens > context_window``.

    Never applies an artificial business ceiling; only respects the provider's real
    physical context window when that window is explicitly known on ``provider``.
    """
    from app.ai.model_profile import ModelProfile, compute_budget
    from app.services.context_builder import estimate_tokens

    profile = getattr(provider, "model_profile", None)
    effective_context: int | None = None
    safety_margin = 256
    if isinstance(profile, ModelProfile):
        budget = compute_budget(profile, input_tokens=0, tool_tokens=0)
        effective_context = int(budget.effective_context)
        safety_margin = int(budget.safety_margin)
    else:
        raw_ctx = getattr(provider, "context_window", None)
        if isinstance(raw_ctx, int) and not isinstance(raw_ctx, bool) and raw_ctx > 0:
            effective_context = raw_ctx
            safety_margin = max(128, (effective_context * 2 + 99) // 100)

    if effective_context is None or effective_context <= 0:
        return int(desired_output)

    input_tokens = estimate_tokens(system_prompt or "") + 64
    for msg in messages:
        if isinstance(msg, dict):
            content = msg.get("content")
            if isinstance(content, str):
                input_tokens += estimate_tokens(content) + 12
            elif content is not None:
                input_tokens += estimate_tokens(json.dumps(content, ensure_ascii=False, default=str)) + 12

    physical_remaining = effective_context - input_tokens - safety_margin
    if physical_remaining <= 0:
        return min(int(desired_output), max(512, effective_context // 4))
    if desired_output > physical_remaining:
        return max(1024, physical_remaining)
    return int(desired_output)


def is_local_ai_endpoint(base_url: str | None, provider_name: str | None = None) -> bool:
    """Return True when the configured AI endpoint targets Ollama or a local host."""
    if isinstance(provider_name, str) and provider_name.strip().lower() == "ollama":
        return True
    raw = base_url.strip() if isinstance(base_url, str) else ""
    if not raw:
        return False
    candidate = raw if "://" in raw else f"http://{raw}"
    try:
        parsed = urlparse(candidate)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
    except ValueError:
        return False
    if not host:
        return False
    if host in _LOCAL_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback:
            return True
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None and mapped.is_loopback:
            return True
    except ValueError:
        pass
    return False


def is_local_provider(provider: Any) -> bool:
    """Return True when an instantiated provider points to Ollama or a local endpoint."""
    if provider is None:
        return False
    return is_local_ai_endpoint(
        getattr(provider, "base_url", None),
        getattr(provider, "provider_name", None),
    )


def resolve_silent_timeout(
    provider: Any,
    *,
    default_timeout: float,
    local_timeout: float,
) -> float:
    """Select a relaxed timeout for local inference and cloud reasoning models."""
    if is_local_provider(provider):
        return float(max(default_timeout, local_timeout))
    if _needs_reasoning_headroom(provider):
        return float(max(default_timeout, 240.0))
    return float(default_timeout)


async def get_effective_silent_daily_limits(
    db: AsyncSession,
    user_id: int,
) -> tuple[int, int]:
    """Return ``(daily_model_calls, daily_estimated_tokens)`` for silent agents.

    Local Ollama / loopback providers receive relaxed daily quotas so unattended
    distillation is not throttled by cloud cost caps.
    """
    row = await db.scalar(
        select(AIProviderSetting)
        .where(
            AIProviderSetting.user_id == int(user_id),
            AIProviderSetting.enabled.is_(True),
            AIProviderSetting.is_active.is_(True),
        )
        .order_by(AIProviderSetting.updated_at.desc(), AIProviderSetting.id.desc())
        .limit(1)
    )
    if row is not None and is_local_ai_endpoint(row.base_url, row.provider_name):
        return (
            int(settings.AGENT_KERNEL_LOCAL_DAILY_MODEL_CALLS_PER_USER),
            int(settings.AGENT_KERNEL_LOCAL_DAILY_ESTIMATED_TOKENS_PER_USER),
        )
    return (
        int(settings.AGENT_KERNEL_DAILY_MODEL_CALLS_PER_USER),
        int(settings.AGENT_KERNEL_DAILY_ESTIMATED_TOKENS_PER_USER),
    )


DISTILLATION_CONCURRENCY_MIN = 1
DISTILLATION_CONCURRENCY_MAX = 10


def _user_distill_concurrency_key(user_id: int) -> str:
    return f"u:{int(user_id)}:distill_conc"


async def get_user_distillation_concurrency_setting(
    db: AsyncSession,
    user_id: int,
) -> int | None:
    """Return explicit user override (1..10), or None for adaptive auto mode."""
    row = await db.get(SystemSetting, _user_distill_concurrency_key(user_id))
    if row is None:
        return None
    raw = str(row.value or "").strip().lower()
    if not raw or raw == "auto":
        return None
    try:
        val = int(raw)
    except ValueError:
        return None
    if DISTILLATION_CONCURRENCY_MIN <= val <= DISTILLATION_CONCURRENCY_MAX:
        return val
    return None


async def set_user_distillation_concurrency_setting(
    db: AsyncSession,
    user_id: int,
    concurrency: int | None,
) -> int | None:
    """Persist per-user distillation concurrency override (None = auto adaptive)."""
    key = _user_distill_concurrency_key(user_id)
    existing = await db.get(SystemSetting, key)
    if concurrency is None:
        if existing is not None:
            await db.delete(existing)
            await db.flush()
        return None
    clamped = max(DISTILLATION_CONCURRENCY_MIN, min(DISTILLATION_CONCURRENCY_MAX, int(concurrency)))
    if existing is None:
        db.add(SystemSetting(key=key, value=str(clamped), updated_by_user_id=int(user_id)))
    else:
        existing.value = str(clamped)
        existing.updated_by_user_id = int(user_id)
    await db.flush()
    return clamped


async def get_distillation_concurrency_state(
    db: AsyncSession,
    user_id: int,
) -> dict[str, Any]:
    """Return full settings + effective concurrency snapshot for Settings UI & worker."""
    row = await db.scalar(
        select(AIProviderSetting)
        .where(
            AIProviderSetting.user_id == int(user_id),
            AIProviderSetting.enabled.is_(True),
            AIProviderSetting.is_active.is_(True),
        )
        .order_by(AIProviderSetting.updated_at.desc(), AIProviderSetting.id.desc())
        .limit(1)
    )
    is_local = bool(row is not None and is_local_ai_endpoint(row.base_url, row.provider_name))
    default_cloud = max(
        DISTILLATION_CONCURRENCY_MIN,
        min(DISTILLATION_CONCURRENCY_MAX, int(getattr(settings, "SILENT_DISTILLATION_MAX_CONCURRENCY", 5))),
    )
    default_local = max(
        DISTILLATION_CONCURRENCY_MIN,
        min(DISTILLATION_CONCURRENCY_MAX, int(getattr(settings, "SILENT_LOCAL_DISTILLATION_MAX_CONCURRENCY", 1))),
    )
    custom = await get_user_distillation_concurrency_setting(db, user_id)

    if custom is not None:
        effective = custom
    elif is_local:
        effective = default_local
    else:
        # Both desktop (SQLite) and cloud (PostgreSQL) run zero-lock LLM calls,
        # so desktop cloud users get the full default concurrency (5) without throttling.
        effective = default_cloud

    return {
        "concurrency": custom,
        "effective_concurrency": effective,
        "is_local_provider": is_local,
        "default_cloud": default_cloud,
        "default_local": default_local,
        "min": DISTILLATION_CONCURRENCY_MIN,
        "max": DISTILLATION_CONCURRENCY_MAX,
    }


async def get_effective_distillation_concurrency(
    db: AsyncSession,
    user_id: int,
) -> int:
    """Return safe concurrent distillation workers for this user.

    Respects explicit per-user Settings override (1..10) for both cloud and high-spec
    local/LAN inference setups. When set to Auto, cloud APIs (both Desktop & Web) default
    to ``SILENT_DISTILLATION_MAX_CONCURRENCY`` (5) and local Ollama / loopback drops to
    ``SILENT_LOCAL_DISTILLATION_MAX_CONCURRENCY`` (1).
    """
    state = await get_distillation_concurrency_state(db, user_id)
    return int(state["effective_concurrency"])


async def call_silent_structured_text(
    provider: Any,
    *,
    messages: list[dict[str, Any]],
    system_prompt: str | None,
    temperature: float,
    base_max_tokens: int,
    reasoning_max_tokens: int = 8192,
    timeout: float,
) -> str:
    """Invoke ``structured_text_call`` with bounded reasoning headroom and cleanup."""
    effective_limit, effort = silent_output_budget(
        provider,
        base_max_tokens,
        reasoning_max_tokens=reasoning_max_tokens,
    )
    old_limit = getattr(provider, "max_output_tokens", None)
    had_limit = hasattr(provider, "max_output_tokens")
    try:
        provider.max_output_tokens = effective_limit
        return await asyncio.wait_for(
            structured_text_call(
                provider,
                messages=messages,
                system_prompt=system_prompt,
                temperature=temperature,
                reasoning_effort=effort,
            ),
            timeout=timeout,
        )
    finally:
        if had_limit:
            provider.max_output_tokens = old_limit


def _callable_target(fn: Any) -> Any:
    side_effect = getattr(fn, "side_effect", None)
    return side_effect if callable(side_effect) else fn


def _accepts_kwarg(fn: Any, name: str) -> bool:
    try:
        sig = inspect.signature(_callable_target(fn))
    except (TypeError, ValueError):
        return False
    return name in sig.parameters or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
    )


def _pass_messages_as_kwarg(fn: Any) -> bool:
    try:
        sig = inspect.signature(_callable_target(fn))
    except (TypeError, ValueError):
        return False
    param = sig.parameters.get("messages")
    if param is not None:
        return param.kind == inspect.Parameter.KEYWORD_ONLY
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    has_var_pos = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
    return has_var_kw and not has_var_pos


async def call_silent_chat(
    provider: Any,
    messages: list[dict[str, Any]],
    *,
    system_prompt: str | None,
    temperature: float | None = 0.1,
    base_max_tokens: int = 1200,
    reasoning_max_tokens: int = 8192,
    timeout: float | None = 35.0,
    use_full_provider_output: bool = False,
) -> str:
    """Invoke ``provider.chat`` with reasoning-aware output headroom and effort."""
    effective_limit, effort = silent_output_budget(
        provider,
        base_max_tokens,
        reasoning_max_tokens=reasoning_max_tokens,
        use_full_provider_output=use_full_provider_output,
    )
    if use_full_provider_output:
        effective_limit = _clamp_output_to_physical_context(
            provider,
            effective_limit,
            system_prompt=system_prompt,
            messages=messages,
        )
    chat_fn = provider.chat
    kwargs: dict[str, Any] = {}
    if system_prompt is not None or _accepts_kwarg(chat_fn, "system_prompt"):
        kwargs["system_prompt"] = system_prompt
    if temperature is not None and _accepts_kwarg(chat_fn, "temperature"):
        kwargs["temperature"] = temperature
    if _accepts_kwarg(chat_fn, "max_tokens"):
        kwargs["max_tokens"] = effective_limit
    if effort is not None and _accepts_kwarg(chat_fn, "reasoning_effort"):
        kwargs["reasoning_effort"] = effort
    old_limit = getattr(provider, "max_output_tokens", None)
    had_limit = hasattr(provider, "max_output_tokens")
    try:
        if "max_tokens" not in kwargs and had_limit:
            provider.max_output_tokens = effective_limit
        coro = (
            chat_fn(messages=messages, **kwargs)
            if _pass_messages_as_kwarg(chat_fn)
            else chat_fn(messages, **kwargs)
        )
        if timeout is None:
            return await coro
        return await asyncio.wait_for(coro, timeout=timeout)
    finally:
        if "max_tokens" not in kwargs and had_limit:
            provider.max_output_tokens = old_limit


async def call_silent_chat_with_retry(
    provider: Any,
    messages: list[dict[str, Any]],
    *,
    system_prompt: str | None,
    temperature: float | None = 0.1,
    base_max_tokens: int = 1200,
    reasoning_max_tokens: int = 2400,
    timeout: float | None = 35.0,
    max_attempts: int = 2,
    stage: str = "silent_chat",
) -> str:
    """Invoke ``call_silent_chat`` with a single bounded retry on timeout.

    Only retries on ``TimeoutError`` / ``asyncio.TimeoutError``. Other exceptions
    are not retried. Each attempt logs a warning with stage, attempt number,
    timeout value, and elapsed time. No sensitive data (prompt, API key) is logged.
    """
    import time
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        start = time.monotonic()
        try:
            return await call_silent_chat(
                provider,
                messages,
                system_prompt=system_prompt,
                temperature=temperature,
                base_max_tokens=base_max_tokens,
                reasoning_max_tokens=reasoning_max_tokens,
                timeout=timeout,
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            elapsed = time.monotonic() - start
            last_exc = exc
            logger.warning(
                "%s LLM call timeout (attempt %d/%d, timeout=%.1fs, elapsed=%.1fs)",
                stage, attempt, max_attempts, timeout or 0.0, elapsed,
            )
            if attempt < max_attempts:
                # Short backoff before retry
                await asyncio.sleep(0.5)
                continue
            # Final attempt exhausted - re-raise to let caller handle
            raise
        except Exception as exc:
            elapsed = time.monotonic() - start
            logger.warning(
                "%s LLM call failed (attempt %d/%d, timeout=%.1fs, elapsed=%.1fs): %s",
                stage, attempt, max_attempts, timeout or 0.0, elapsed, type(exc).__name__,
            )
            # Non-timeout exceptions are not retried
            raise
    # Should not reach here, but for type checker
    raise last_exc or RuntimeError("call_silent_chat_with_retry exhausted without result")


async def get_active_ai_config_state(
    db: AsyncSession,
    user_id: int,
) -> tuple[str | None, datetime | None]:
    """Return a non-secret fingerprint and updated_at of the user's active AI setting."""
    row = await db.scalar(
        select(AIProviderSetting)
        .where(
            AIProviderSetting.user_id == int(user_id),
            AIProviderSetting.enabled.is_(True),
            AIProviderSetting.is_active.is_(True),
        )
        .order_by(AIProviderSetting.updated_at.desc(), AIProviderSetting.id.desc())
        .limit(1)
    )
    if row is None:
        return None, None
    updated = to_db_utc(row.updated_at) if row.updated_at else None
    raw = "|".join([
        str(row.id or ""),
        str(row.provider_name or ""),
        str(row.api_protocol or ""),
        str(row.model or ""),
        str(row.base_url or ""),
        updated.isoformat() if updated else "",
    ])
    fp = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return fp, updated


_PAIRED_QUEUE_TASKS_WITH_RUN_AUDIT = frozenset({
    "distill_chapter",
    "distill_exam",
    "distill",
})


async def is_silent_agent_in_backoff(
    db: AsyncSession,
    user_id: int,
    *,
    agent: str,
    now: datetime,
    window_hours: int = 12,
    max_consecutive_failures: int = 2,
    cooldown_minutes: int = 15,
    config_fingerprint: str | None = None,
    config_updated_at: datetime | None = None,
) -> bool:
    """Pause unattended retries after consecutive failures until cooldown or config change.

    Excludes paired queue-wrapper tasks (whose actual executions already log dedicated
    ``*_run`` audit rows) so a single failure is never double-counted into instant backoff,
    and automatically enters half-open probe mode once ``cooldown_minutes`` have elapsed
    since the latest failure instead of deadlocking for the entire ``window_hours`` window.
    """
    if max_consecutive_failures <= 0:
        return False
    moment = to_db_utc(now)
    since = moment - timedelta(hours=max(1, int(window_hours)))
    ts_col = func.coalesce(AgentJob.started_at, AgentJob.created_at)
    stmt = select(AgentJob).where(
        AgentJob.user_id == int(user_id),
        AgentJob.agent == agent,
        AgentJob.status.in_(("completed", "failed")),
        ts_col >= since,
    )
    if agent in ("chapter_distill", "exam_distill", "learner_dna_distill"):
        stmt = stmt.where(AgentJob.task.notin_(_PAIRED_QUEUE_TASKS_WITH_RUN_AUDIT))
    recent = list(
        (
            await db.scalars(
                stmt.order_by(ts_col.desc(), AgentJob.id.desc())
                .limit(max_consecutive_failures)
            )
        ).all()
    )
    if len(recent) < max_consecutive_failures:
        return False
    if any(job.status != "failed" for job in recent):
        return False

    latest = recent[0]
    latest_ts = to_db_utc(latest.started_at or latest.created_at) if (latest.started_at or latest.created_at) else None
    if latest_ts is not None and cooldown_minutes > 0:
        if moment - latest_ts >= timedelta(minutes=int(cooldown_minutes)):
            return False
    if config_updated_at is not None and latest_ts is not None:
        if to_db_utc(config_updated_at) > latest_ts:
            return False

    if config_fingerprint is not None:
        for job in recent:
            stored_fp = (job.result or {}).get("provider_fingerprint") if isinstance(job.result, dict) else None
            if stored_fp and stored_fp != config_fingerprint:
                return False

    return True
