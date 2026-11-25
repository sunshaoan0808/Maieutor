"""Shared account policies and mutations for U1 HTTP and administrator CLI."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth import hash_password, password_fits_bcrypt
from app.config import settings
from app.models.account import AccountEvent, AccountToken, InviteCode, SystemSetting
from app.models.user import User
from app.utils.utc import utc_now_db

_USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fff]+$")
_INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
REGISTRATION_MODES = ("open", "invite", "closed")


def username_key(username: str) -> str:
    return username.strip().casefold()


def validate_username(username: str) -> str:
    value = username.strip()
    if not 2 <= len(value) <= 50:
        raise HTTPException(400, "用户名长度需在 2-50 之间")
    if len(username_key(value)) > 50:
        raise HTTPException(400, "用户名规范化后长度不能超过 50 位")
    if not _USERNAME_RE.fullmatch(value):
        raise HTTPException(400, "用户名仅允许字母、数字、下划线和中文")
    return value


def validate_new_password(password: str, username: str) -> None:
    if len(password) < settings.AUTH_PASSWORD_MIN_LENGTH:
        raise HTTPException(400, "密码不能小于系统要求的最小长度")
    if not password_fits_bcrypt(password):
        raise HTTPException(400, "密码 UTF-8 编码后不能超过 72 字节")
    if username_key(username) in password.casefold():
        raise HTTPException(400, "密码不能包含用户名")


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def invite_digest(code: str) -> str:
    return token_digest(re.sub(r"[\s-]", "", code).upper())


def display_invite_code() -> str:
    raw = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(12))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


async def lock_account_writes(db: AsyncSession) -> None:
    """Serialize first registration, invite consumption and final-admin changes.

    A stable row is used for both PostgreSQL (row update lock) and SQLite
    (early write lock), so SELECT-count races cannot promote two first users.
    """
    await db.execute(text(
        "INSERT INTO system_settings (key,value) VALUES ('account_bootstrap_lock','locked') "
        "ON CONFLICT (key) DO NOTHING"
    ))
    await db.execute(text(
        "UPDATE system_settings SET value = value WHERE key='account_bootstrap_lock'"
    ))


async def registration_mode(db: AsyncSession) -> tuple[str, str]:
    value = await db.scalar(select(SystemSetting.value).where(SystemSetting.key == "registration_mode"))
    if value in REGISTRATION_MODES:
        return value, "admin"
    return settings.REGISTRATION_MODE, "env"


async def set_registration_mode(db: AsyncSession, mode: str, actor_id: int | None) -> None:
    if mode not in REGISTRATION_MODES:
        raise HTTPException(422, "不支持的注册方式")
    row = await db.get(SystemSetting, "registration_mode")
    if row:
        row.value = mode
        row.updated_by_user_id = actor_id
        row.updated_at = utc_now_db()
    else:
        db.add(SystemSetting(key="registration_mode", value=mode, updated_by_user_id=actor_id))


async def account_event(
    db: AsyncSession, action: str, *, actor_id: int | None = None,
    target_id: int | None = None, detail: dict | None = None, ip: str | None = None
) -> None:
    db.add(AccountEvent(
        actor_user_id=actor_id, target_user_id=target_id,
        action=action, detail=detail or {}, ip=ip[:64] if ip else None,
    ))


async def new_reset_token(
    db: AsyncSession, user: User, *, hours: int | None = None,
    days: int | None = None, creator_id: int | None = None, ip: str | None = None,
) -> tuple[str, str]:
    """Invalidate outstanding reset links; return raw token only this once."""
    if hours is None and days is None:
        hours = settings.ADMIN_RESET_LINK_HOURS
    now = utc_now_db()
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose == "password_reset",
        AccountToken.used_at.is_(None),
    ).values(used_at=now))
    token = secrets.token_urlsafe(32)
    expires = now + (timedelta(days=days) if days is not None else timedelta(hours=hours))
    db.add(AccountToken(
        user_id=user.id, purpose="password_reset", token_hash=token_digest(token),
        created_by_user_id=creator_id, request_ip=(ip or "")[:64] or None, expires_at=expires,
    ))
    return token, expires.isoformat() + "Z"


async def reset_password_by_token(db: AsyncSession, token: str, new_password: str) -> User:
    if not 20 <= len(token) <= 512:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    # PostgreSQL's row lock and SQLite's transaction-wide write lock need
    # the same serialization boundary before reading the one-time token.
    await lock_account_writes(db)
    row = await db.scalar(select(AccountToken).where(
        AccountToken.token_hash == token_digest(token),
        AccountToken.purpose == "password_reset",
    ).with_for_update())
    now = utc_now_db()
    if not row or row.used_at or row.expires_at <= now:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    user = await db.scalar(select(User).where(User.id == row.user_id, User.is_active.is_(True)).with_for_update())
    if user is None:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    validate_new_password(new_password, user.username)
    hashed = await run_in_threadpool(hash_password, new_password)
    claim = await db.execute(update(AccountToken).where(
        AccountToken.id == row.id,
        AccountToken.used_at.is_(None),
        AccountToken.expires_at > now,
    ).values(used_at=now))
    if claim.rowcount != 1:
        raise HTTPException(400, "链接无效或已过期，请重新获取")
    user.hashed_password = hashed
    user.password_changed_at = now
    user.token_version = int(user.token_version or 0) + 1
    user.failed_login_count = 0
    user.login_failed_window_started_at = None
    user.login_locked_until = None
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose == "password_reset",
        AccountToken.used_at.is_(None),
    ).values(used_at=now))
    await account_event(db, "password_reset", target_id=int(user.id))
    return user


async def find_user(db: AsyncSession, identifier: str) -> User | None:
    return await db.scalar(select(User).where(
        User.username_key == username_key(identifier)
    ))


async def active_admin_count(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(User).where(
        User.is_admin.is_(True), User.is_active.is_(True)
    )) or 0)
