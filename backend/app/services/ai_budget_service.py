"""Per-user app-wide AI budget enforcement and usage accounting.

Every user-scoped provider created by ``AIProviderFactory`` passes through
``ensure_ai_budget``. Usage reported by the adapters is folded into one
monthly ledger, so chat, extraction, review, chapter quizzes and background
pre-generation all share the same allowance.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.ai_budget import AIBudgetSetting, AIUsageMonthly

log = logging.getLogger(__name__)

BUDGET_EXCEEDED_CODE = "AI_BUDGET_EXCEEDED"
CST = timezone(timedelta(hours=8))
_usage_tasks: set[asyncio.Task] = set()
_usage_session_factory = None


def set_usage_session_factory(factory) -> None:
    """Tests inject their isolated SQLite session factory for ledger writes."""
    global _usage_session_factory
    _usage_session_factory = factory


def period_key(now: datetime | None = None) -> str:
    """Return the user-facing budget period (China Standard Time month)."""
    current = now.astimezone(CST) if now and now.tzinfo else (now or datetime.now(CST))
    return current.strftime("%Y-%m")


def _default_limit() -> int:
    return max(10_000, int(getattr(settings, "AI_MONTHLY_TOKEN_BUDGET_DEFAULT", 2_000_000)))


async def _get_setting(db: AsyncSession, user_id: int) -> AIBudgetSetting | None:
    return await db.scalar(select(AIBudgetSetting).where(AIBudgetSetting.user_id == user_id))


async def _get_usage(db: AsyncSession, user_id: int, period: str) -> AIUsageMonthly | None:
    return await db.scalar(
        select(AIUsageMonthly).where(
            AIUsageMonthly.user_id == user_id,
            AIUsageMonthly.period_key == period,
        )
    )


def _state_dict(setting: AIBudgetSetting | None, usage: AIUsageMonthly | None, period: str) -> dict[str, Any]:
    limit = int(setting.monthly_token_limit) if setting else _default_limit()
    enabled = bool(setting.enabled) if setting else bool(getattr(settings, "AI_BUDGET_ENABLED", True))
    used = int(usage.total_tokens) if usage else 0
    calls = int(usage.calls) if usage else 0
    cost = float(usage.cost_usd or 0.0) if usage else 0.0
    consent = bool(setting and setting.overage_consent_period == period)
    exceeded = enabled and used >= limit
    return {
        "period": period,
        "enabled": enabled,
        "monthly_token_limit": limit,
        "used_tokens": used,
        "remaining_tokens": max(0, limit - used),
        "usage_percent": round((used / limit * 100) if limit else 0, 1),
        "calls": calls,
        "cost_usd": round(cost, 6),
        "exceeded": exceeded,
        "overage_consent": consent,
        "blocked": bool(exceeded and not consent),
    }


async def get_budget_state(db: AsyncSession, user_id: int, now: datetime | None = None) -> dict[str, Any]:
    period = period_key(now)
    return _state_dict(await _get_setting(db, user_id), await _get_usage(db, user_id, period), period)


async def ensure_ai_budget(db: AsyncSession, user_id: int) -> None:
    """Raise a machine-readable 402 before creating an LLM provider."""
    period = period_key()
    setting = await _get_setting(db, user_id)
    state = _state_dict(setting, await _get_usage(db, user_id, period), period)
    if state["blocked"]:
        raise HTTPException(
            status_code=402,
            detail={
                "code": BUDGET_EXCEEDED_CODE,
                "message": (
                    "本月 AI Token 预算已用尽。为免继续超出预算，已暂停调用大模型；"
                    "你可以提高预算，或确认同意本月继续使用。"
                ),
                "budget": state,
            },
        )


async def update_budget(
    db: AsyncSession,
    user_id: int,
    *,
    monthly_token_limit: int | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    setting = await _get_setting(db, user_id)
    if setting is None:
        setting = AIBudgetSetting(
            user_id=user_id,
            monthly_token_limit=_default_limit(),
            enabled=True,
        )
        db.add(setting)
    if monthly_token_limit is not None:
        if monthly_token_limit < 10_000 or monthly_token_limit > 1_000_000_000:
            raise HTTPException(status_code=422, detail="预算必须介于 10,000 和 1,000,000,000 Token 之间")
        setting.monthly_token_limit = int(monthly_token_limit)
    if enabled is not None:
        setting.enabled = bool(enabled)
    await db.commit()
    await db.refresh(setting)
    return await get_budget_state(db, user_id)


async def consent_to_overage(db: AsyncSession, user_id: int, now: datetime | None = None) -> dict[str, Any]:
    """Allow the current month to continue after the limit was reached."""
    setting = await _get_setting(db, user_id)
    if setting is None:
        setting = AIBudgetSetting(
            user_id=user_id,
            monthly_token_limit=_default_limit(),
            enabled=True,
        )
        db.add(setting)
    setting.overage_consent_period = period_key(now)
    await db.commit()
    return await get_budget_state(db, user_id, now)


async def revoke_overage_consent(db: AsyncSession, user_id: int) -> dict[str, Any]:
    setting = await _get_setting(db, user_id)
    if setting is not None:
        setting.overage_consent_period = None
        await db.commit()
    return await get_budget_state(db, user_id)


async def record_usage(db: AsyncSession, user_id: int, usage: dict[str, Any]) -> None:
    """Fold one provider-reported usage snapshot into the monthly ledger."""
    input_tokens = max(0, int(usage.get("input_tokens") or 0))
    output_tokens = max(0, int(usage.get("output_tokens") or 0))
    total_tokens = max(0, int(usage.get("total_tokens") or (input_tokens + output_tokens)))
    if total_tokens <= 0:
        return
    period = period_key()
    for _attempt in range(3):
        try:
            row = await _get_usage(db, user_id, period)
            if row is None:
                row = AIUsageMonthly(user_id=user_id, period_key=period)
                db.add(row)
            row.input_tokens = int(row.input_tokens or 0) + input_tokens
            row.output_tokens = int(row.output_tokens or 0) + output_tokens
            row.total_tokens = int(row.total_tokens or 0) + total_tokens
            row.calls = int(row.calls or 0) + 1
            cost = usage.get("configured_cost_usd")
            if cost is not None:
                row.cost_usd = round(float(row.cost_usd or 0.0) + float(cost), 8)
            await db.commit()
            return
        except IntegrityError:
            # Concurrent first call of the month: the other task inserted the
            # ledger row; roll back and fold this snapshot in on the next pass.
            await db.rollback()


async def _persist_usage(user_id: int, usage: dict[str, Any]) -> None:
    if _usage_session_factory is not None:
        factory = _usage_session_factory
    else:
        from app.database import async_session_maker as factory

    try:
        async with factory() as db:
            await record_usage(db, user_id, usage)
    except Exception as exc:  # accounting must never break the learner's call
        log.warning("AI usage accounting failed user=%s: %s", user_id, exc)


def schedule_usage_record(user_id: int, usage: dict[str, Any]) -> None:
    """Queue usage accounting from a sync adapter callback."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_persist_usage(user_id, dict(usage)))
    _usage_tasks.add(task)
    task.add_done_callback(_usage_tasks.discard)


async def flush_usage_tasks() -> None:
    """Test hook: wait until queued usage snapshots have landed."""
    if _usage_tasks:
        await asyncio.gather(*list(_usage_tasks), return_exceptions=True)
