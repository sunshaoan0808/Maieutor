"""Email challenge lifecycle shared by registration, self service, and U2 reset."""
from __future__ import annotations

import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.account import AccountToken
from app.models.user import User
from app.services.account_service import account_event, lock_account_writes, token_digest
from app.utils.utc import utc_now_db


def choose_locale(user: User, header_locale: str | None = None) -> str:
    return user.locale or (header_locale if header_locale in {"zh-CN", "en-US"} else "zh-CN")


async def _mail_count(db: AsyncSession, user_id: int, purposes: tuple[str, ...]) -> int:
    now = utc_now_db()
    return int(await db.scalar(select(func.count()).select_from(AccountToken).where(
        AccountToken.user_id == user_id,
        AccountToken.purpose.in_(purposes),
        AccountToken.created_at >= now - timedelta(hours=1),
        AccountToken.created_by_user_id.is_(None),
    )) or 0)


async def issue_email_token(
    db: AsyncSession, user: User, purpose: str, *,
    target_email: str | None = None, minutes: int | None = None, hours: int | None = None,
) -> str:
    if purpose not in {"password_reset", "email_verify", "email_change"}:
        raise ValueError("unsupported_email_token_purpose")
    now = utc_now_db()
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose == purpose,
        AccountToken.used_at.is_(None),
    ).values(used_at=now))
    token = secrets.token_urlsafe(32)
    expire = now + (
        timedelta(minutes=minutes) if minutes is not None
        else timedelta(hours=hours if hours is not None else settings.EMAIL_VERIFY_TOKEN_HOURS)
    )
    db.add(AccountToken(
        user_id=int(user.id), purpose=purpose,
        token_hash=token_digest(token), target_email=(target_email or user.email).lower(),
        expires_at=expire,
    ))
    return token


async def request_mail_token(
    db: AsyncSession, user: User, purpose: str, *,
    limited: bool = True, target_email: str | None = None,
) -> str | None:
    """Serialized rate check; caller commits before external SMTP transport."""
    await lock_account_writes(db)
    group = ("email_verify", "email_change") if purpose in ("email_verify", "email_change") else (purpose,)
    if limited and await _mail_count(db, int(user.id), group) >= 3:
        return None
    return await issue_email_token(
        db, user, purpose, target_email=target_email,
        minutes=settings.EMAIL_RESET_TOKEN_MINUTES if purpose == "password_reset" else None,
        hours=settings.EMAIL_VERIFY_TOKEN_HOURS,
    )


async def consume_email_token(db: AsyncSession, token: str) -> tuple[str, User]:
    if not 20 <= len(token) <= 512:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    await lock_account_writes(db)
    row = await db.scalar(select(AccountToken).where(
        AccountToken.token_hash == token_digest(token),
        AccountToken.purpose.in_(("email_verify", "email_change")),
    ).with_for_update())
    now = utc_now_db()
    if row is None or row.used_at or row.expires_at <= now:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    user = await db.scalar(select(User).where(
        User.id == row.user_id, User.is_active.is_(True)
    ).with_for_update())
    if user is None:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    if row.purpose == "email_verify":
        if user.email.lower() != row.target_email:
            raise HTTPException(400, "链接无效或已过期，请重新获取")
        user.email_verified_at = now
        outcome = "verified"
        await account_event(db, "email_verified", actor_id=int(user.id), target_id=int(user.id))
    else:
        if not user.pending_email or user.pending_email.lower() != row.target_email:
            raise HTTPException(400, "链接无效或已过期，请重新获取")
        collision = await db.scalar(select(User.id).where(
            func.lower(User.email) == row.target_email, User.id != user.id))
        if collision:
            raise HTTPException(400, "这个邮箱无法使用")
        user.email = row.target_email
        user.pending_email = None
        user.email_verified_at = now
        outcome = "changed"
        await account_event(db, "email_changed", actor_id=int(user.id), target_id=int(user.id))
        await db.execute(update(AccountToken).where(
            AccountToken.user_id == user.id, AccountToken.purpose == "email_verify",
            AccountToken.used_at.is_(None),
        ).values(used_at=now))
    claim = await db.execute(update(AccountToken).where(
        AccountToken.id == row.id, AccountToken.used_at.is_(None),
        AccountToken.expires_at > now,
    ).values(used_at=now))
    if claim.rowcount != 1:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id, AccountToken.purpose == row.purpose,
        AccountToken.used_at.is_(None),
    ).values(used_at=now))
    return outcome, user
