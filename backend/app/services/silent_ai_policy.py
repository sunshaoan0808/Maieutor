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
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.request_params import is_thinking_model
from app.ai.structured import IncompleteResponse, InvalidCandidate, structured_text_call
from app.models.agent import AgentJob
from app.models.ai_settings import AIProviderSetting
from app.utils.utc import to_db_utc

logger = logging.getLogger(__name__)

_SAFE_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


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


def _needs_reasoning_headroom(provider: Any) -> bool:
    model = str(getattr(provider, "model", "") or "")
    protocol = str(getattr(provider, "api_protocol", "") or "").lower()
    if is_thinking_model(model):
        return True
    if protocol == "responses":
        return True
    lower = model.lower()
    if any(tok in lower for tok in ("reason", "think", "-r1", "_r1")):
        return True
    profile = getattr(provider, "model_profile", None)
    if profile is not None and bool(getattr(profile, "reasoning", False)):
        return True
    return False


def silent_output_budget(
    provider: Any,
    base_max_tokens: int,
    *,
    reasoning_max_tokens: int = 2400,
) -> tuple[int, str | None]:
    """Compute a safe ``(max_output_tokens, reasoning_effort)`` pair for silent calls.

    Never raises the provider's configured ceiling. Gives reasoning / Responses
    models enough room so internal thinking does not starve short JSON answers.
    """
    model = str(getattr(provider, "model", "") or "")
    needs_headroom = _needs_reasoning_headroom(provider)
    desired = max(int(base_max_tokens), int(reasoning_max_tokens)) if needs_headroom else max(int(base_max_tokens), 900)
    ceiling = getattr(provider, "max_output_tokens", None)
    if isinstance(ceiling, int) and ceiling > 0:
        effective = min(ceiling, desired)
    else:
        effective = desired
    effort = "low" if is_thinking_model(model) else None
    return effective, effort


async def call_silent_structured_text(
    provider: Any,
    *,
    messages: list[dict[str, Any]],
    system_prompt: str | None,
    temperature: float,
    base_max_tokens: int,
    reasoning_max_tokens: int = 2400,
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
    reasoning_max_tokens: int = 2400,
    timeout: float | None = 35.0,
) -> str:
    """Invoke ``provider.chat`` with reasoning-aware output headroom and effort."""
    effective_limit, effort = silent_output_budget(
        provider,
        base_max_tokens,
        reasoning_max_tokens=reasoning_max_tokens,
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


async def is_silent_agent_in_backoff(
    db: AsyncSession,
    user_id: int,
    *,
    agent: str,
    now: datetime,
    window_hours: int = 12,
    max_consecutive_failures: int = 2,
    config_fingerprint: str | None = None,
    config_updated_at: datetime | None = None,
) -> bool:
    """Pause unattended retries after consecutive failures until cooldown or config change."""
    if max_consecutive_failures <= 0:
        return False
    moment = to_db_utc(now)
    since = moment - timedelta(hours=max(1, int(window_hours)))
    ts_col = func.coalesce(AgentJob.started_at, AgentJob.created_at)
    recent = list(
        (
            await db.scalars(
                select(AgentJob)
                .where(
                    AgentJob.user_id == int(user_id),
                    AgentJob.agent == agent,
                    AgentJob.status.in_(("completed", "failed")),
                    ts_col >= since,
                )
                .order_by(ts_col.desc(), AgentJob.id.desc())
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
    if config_updated_at is not None and latest_ts is not None:
        if to_db_utc(config_updated_at) > latest_ts:
            return False

    if config_fingerprint is not None:
        for job in recent:
            stored_fp = (job.result or {}).get("provider_fingerprint") if isinstance(job.result, dict) else None
            if stored_fp and stored_fp != config_fingerprint:
                return False

    return True
