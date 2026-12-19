"""Authenticated site administration (U1). No user-derived owner IDs."""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.auth import get_current_user, hash_password
from app.config import settings
from app.database import get_db
from app.models.account import AccountEvent, InviteCode
from app.models.user import User
from app.services.account_service import (
    account_event, active_admin_count, display_invite_code, invite_digest,
    lock_account_writes, new_reset_token, registration_mode, set_registration_mode,
    username_key, validate_username,
)
from app.utils.utc import to_utc_iso, utc_now_db

router = APIRouter()


async def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.is_active or not current_user.is_admin:
        raise HTTPException(403, "需要管理员权限")
    return current_user


def _user_info(user: User) -> dict:
    return {
        "id": int(user.id), "username": user.username, "email": user.email,
        "is_admin": bool(user.is_admin), "is_active": bool(user.is_active),
        "created_at": to_utc_iso(user.created_at) if user.created_at else None,
        "last_login_at": to_utc_iso(user.last_login_at) if user.last_login_at else None,
    }


@router.get("/users")
async def list_users(
    query: str = "", page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db), _admin: User = Depends(get_current_admin),
):
    clause = User.id > 0
    if query.strip():
        escaped = query.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        term = f"%{escaped}%"
        clause = or_(func.lower(User.email).like(term, escape="\\"),
                     User.username_key.like(term, escape="\\"))
    total = await db.scalar(select(func.count()).select_from(User).where(clause))
    result = await db.scalars(select(User).where(clause).order_by(User.id).offset((page - 1)*page_size).limit(page_size))
    return {"items": [_user_info(user) for user in result.all()], "total": int(total or 0), "page": page, "page_size": page_size}


class CreateUser(BaseModel):
    username: str
    email: EmailStr


@router.post("/users")
async def create_user(
    body: CreateUser, response: Response, db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    name = validate_username(body.username)
    # The invite/first-user gate shares a DB writer lock with administrator actions.
    random_password = secrets.token_urlsafe(32)
    hashed = await run_in_threadpool(hash_password, random_password)
    try:
        await lock_account_writes(db)
        if await db.scalar(select(User.id).where(or_(
            User.username_key == username_key(name),
            func.lower(User.email) == str(body.email).lower(),
        ))):
            raise HTTPException(400, "注册信息无法使用，请检查后重试")
        user = User(username=name, username_key=username_key(name),
                    email=str(body.email).lower(), hashed_password=hashed, is_admin=False)
        db.add(user)
        await db.flush()
        await db.refresh(user)
        try:
            from app.services.understanding_runtime import ensure_default_understanding_preferences
            await ensure_default_understanding_preferences(db, int(user.id))
        except Exception:
            pass
        token, expires = await new_reset_token(
            db, user, days=settings.ADMIN_SETUP_LINK_DAYS, creator_id=int(admin.id))
        await account_event(db, "user_created_by_admin", actor_id=int(admin.id), target_id=int(user.id))
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(400, "注册信息无法使用，请检查后重试") from exc
    response.headers["Cache-Control"] = "no-store"
    return {"user": _user_info(user), "token": token, "expires_at": expires}


@router.post("/users/{user_id}/reset-link")
async def reset_link(
    user_id: int, response: Response,
    db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin),
):
    await lock_account_writes(db)
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not user:
        raise HTTPException(404, "用户不存在")
    token, expires = await new_reset_token(db, user, creator_id=int(admin.id))
    await account_event(db, "reset_link_created", actor_id=int(admin.id), target_id=user_id)
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "expires_at": expires}


class EditUser(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


@router.patch("/users/{user_id}")
async def edit_user(
    user_id: int, body: EditUser,
    db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin),
):
    if body.is_active is None and body.is_admin is None:
        raise HTTPException(422, "没有要修改的字段")
    await lock_account_writes(db)
    # The auth dependency ran before the lock: revalidate the admin afterwards.
    actor = await db.get(User, admin.id, populate_existing=True)
    if not actor or not actor.is_active or not actor.is_admin:
        raise HTTPException(403, "需要管理员权限")
    user = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not user:
        raise HTTPException(404, "用户不存在")
    if user.id == actor.id and (body.is_active is False or body.is_admin is False):
        raise HTTPException(400, "不能停用或降级你自己")
    if body.is_active is True and not user.is_active:
        from app.services.account_deletion_journal import account_identity, read_latest
        for item in read_latest().values():
            if (item["user_id"] == int(user.id)
                    and item["account_created_at"] == account_identity(user)):
                raise HTTPException(409, "注销清理中的账号不能恢复")
    new_active = user.is_active if body.is_active is None else body.is_active
    new_admin = user.is_admin if body.is_admin is None else body.is_admin
    if user.is_active and user.is_admin and (not new_active or not new_admin):
        if await active_admin_count(db) <= 1:
            raise HTTPException(400, "至少要保留一个管理员")
    if user.is_active != new_active:
        user.is_active = new_active
        if not new_active:
            user.token_version = int(user.token_version or 0) + 1
        await account_event(db, "user_enabled" if new_active else "user_disabled",
                            actor_id=int(actor.id), target_id=int(user.id))
    if user.is_admin != new_admin:
        user.is_admin = new_admin
        await account_event(db, "admin_granted" if new_admin else "admin_revoked",
                            actor_id=int(actor.id), target_id=int(user.id))
    return _user_info(user)


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db), _admin: User = Depends(get_current_admin)):
    mode, source = await registration_mode(db)
    from app.services.mailer import mail_enabled
    return {
        "registration_mode": mode, "registration_mode_source": source,
        "email_enabled": mail_enabled(),
        "smtp_host": settings.SMTP_HOST.strip(),
        "public_base_url_set": bool(settings.PUBLIC_BASE_URL.strip()),
    }


class EditSettings(BaseModel):
    registration_mode: Literal["open", "invite", "closed"]


@router.put("/settings")
async def edit_settings(
    body: EditSettings, db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    await lock_account_writes(db)
    old_mode, _ = await registration_mode(db)
    await set_registration_mode(db, body.registration_mode, int(admin.id))
    await account_event(db, "registration_mode_changed", actor_id=int(admin.id),
                        detail={"old": old_mode, "new": body.registration_mode})
    return {"registration_mode": body.registration_mode, "registration_mode_source": "admin"}


def _invite_info(row: InviteCode) -> dict:
    now = utc_now_db()
    status = ("revoked" if row.revoked_at else "expired" if row.expires_at <= now
              else "used_up" if row.used_count >= row.max_uses else "active")
    return {
        "id": int(row.id), "note": row.note, "code_hint": row.code_hint,
        "max_uses": int(row.max_uses), "used_count": int(row.used_count),
        "expires_at": to_utc_iso(row.expires_at),
        "revoked_at": to_utc_iso(row.revoked_at) if row.revoked_at else None,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
        "status": status,
    }


@router.get("/invites")
async def list_invites(db: AsyncSession = Depends(get_db), _admin: User = Depends(get_current_admin)):
    rows = (await db.scalars(select(InviteCode).order_by(InviteCode.id.desc()).limit(200))).all()
    return [_invite_info(row) for row in rows]


class NewInvite(BaseModel):
    note: str = Field(default="", max_length=100)
    max_uses: int = Field(default=1, ge=1, le=100)
    expires_in_days: int = Field(default=7, ge=1, le=90)


@router.post("/invites")
async def create_invite(
    body: NewInvite, response: Response, db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    code = display_invite_code()
    row = InviteCode(
        code_hash=invite_digest(code), code_hint=code.replace("-", "")[-4:],
        note=body.note, max_uses=body.max_uses, used_count=0,
        expires_at=utc_now_db() + timedelta(days=body.expires_in_days),
        created_by_user_id=int(admin.id),
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    await account_event(db, "invite_created", actor_id=int(admin.id),
                        detail={"invite_id": row.id, "max_uses": body.max_uses})
    response.headers["Cache-Control"] = "no-store"
    return {"invite": _invite_info(row), "code": code}


@router.delete("/invites/{invite_id}")
async def revoke_invite(
    invite_id: int, db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    row = await db.scalar(select(InviteCode).where(InviteCode.id == invite_id).with_for_update())
    if not row:
        raise HTTPException(404, "邀请码不存在")
    if not row.revoked_at:
        row.revoked_at = utc_now_db()
        await account_event(db, "invite_revoked", actor_id=int(admin.id),
                            detail={"invite_id": row.id})
    return _invite_info(row)


@router.post("/email/test")
async def test_email_service(
    db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin),
):
    from app.services.mailer import mail_enabled, send_mail
    from app.services.mail_templates import test_mail
    if not mail_enabled():
        raise HTTPException(400, "这个站点没有开启邮件服务")
    subject, text_body, html_body = test_mail(admin.locale or "zh-CN")
    email = str(admin.email)
    # Release the auth DB read transaction before potentially slow SMTP.
    await db.rollback()
    try:
        await send_mail(email, subject, text_body, html_body)
    except RuntimeError as exc:
        import re
        detail = str(exc)
        kind = detail if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", detail) else "SMTPError"
        raise HTTPException(503, f"邮件发送失败：{kind}") from None
    return {"ok": True, "email": email}


class AdminDeleteAccountRequest(BaseModel):
    password: str


@router.delete("/users/{user_id}")
async def delete_other_account(
    user_id: int, body: AdminDeleteAccountRequest,
    db: AsyncSession = Depends(get_db),
    admin: User = Depends(get_current_admin),
):
    from app.auth import verify_password
    from app.routers.auth import _ensure_login_not_throttled, _record_account_login_failure
    from app.services.account_deletion import (
        account_deletion_runner, resume_deletion, start_deletion,
    )
    if int(user_id) == int(admin.id):
        raise HTTPException(400, "管理员请到账号设置注销自己的账号")
    _ensure_login_not_throttled(admin.username, admin)
    if not await run_in_threadpool(verify_password, body.password, admin.hashed_password):
        await _record_account_login_failure(db, admin)
        await db.commit()
        raise HTTPException(400, "当前密码不正确")
    actor_id = int(admin.id)
    await db.rollback()
    intent = await start_deletion(int(user_id), actor_user_id=actor_id)
    account_deletion_runner.submit(
        int(user_id), lambda: resume_deletion(intent["deletion_id"])
    )
    return intent


@router.get("/events")
async def list_events(
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db), _admin: User = Depends(get_current_admin),
):
    events = (await db.scalars(select(AccountEvent).order_by(AccountEvent.id.desc()).limit(limit))).all()
    ids = {value for row in events for value in (row.actor_user_id, row.target_user_id) if value}
    names = {}
    if ids:
        names = dict((await db.execute(select(User.id, User.username).where(User.id.in_(ids)))).all())
    return [{"id": row.id, "action": row.action, "actor_username": names.get(row.actor_user_id),
             "target_username": names.get(row.target_user_id), "detail": row.detail or {},
             "created_at": to_utc_iso(row.created_at) if row.created_at else None} for row in events]
