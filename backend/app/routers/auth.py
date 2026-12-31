"""认证路由：注册、登录、获取当前用户"""
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db
import hashlib
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Literal
import jwt
from jwt import InvalidTokenError

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Response, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, or_, delete, func, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import (
    MAX_BCRYPT_PASSWORD_BYTES,
    create_access_token,
    get_current_user,
    hash_password,
    is_secure_cookie_environment,
    password_fits_bcrypt,
    verify_password,
)
from starlette.concurrency import run_in_threadpool
from app.config import settings
from app.utils.demo_guard import ensure_not_locked_demo_account, is_locked_demo_account
from app.database import get_db
from app.models.user import User
from app.models.auth_desktop_code import AuthDesktopCode
from app.models.revoked_session_token import RevokedSessionToken
from app.models.account import AccountToken, InviteCode
from app.services.account_service import (
    validate_username, validate_new_password, username_key, invite_digest,
    lock_account_writes, registration_mode, account_event, token_digest,
    reset_password_by_token,
)
from sqlalchemy.exc import IntegrityError
from app.services.mailer import mail_enabled, send_mail, safe_send_mail
from app.services.mail_templates import (
    password_reset as password_reset_template,
    verify_email as verify_email_template,
    security_alert as security_alert_template,
)
from app.services.email_account import (
    consume_email_token, request_mail_token, choose_locale,
)


router = APIRouter()

_USERNAME_RE = re.compile(r'^[\w\u4e00-\u9fff]+$')
_failed_logins: dict[str, deque[float]] = defaultdict(deque)
MAX_FAILED_LOGIN_BUCKETS = 10_000


def _login_key(username: str) -> str:
    return username.strip().casefold()


def _prune_login_attempts(key: str, now: float) -> deque[float]:
    attempts = _failed_logins.get(key, deque())
    while attempts and now - attempts[0] >= settings.AUTH_ACCOUNT_WINDOW_SECONDS:
        attempts.popleft()
    if not attempts:
        _failed_logins.pop(key, None)
        return deque()
    return attempts


def _ensure_login_not_throttled(username: str, user: User | None = None) -> None:
    attempts = _prune_login_attempts(_login_key(username), time.monotonic())
    if len(attempts) >= settings.AUTH_ACCOUNT_MAX_FAILURES:
        raise HTTPException(status_code=429, detail="登录尝试过于频繁，请稍后再试", headers={"Retry-After": str(settings.AUTH_ACCOUNT_WINDOW_SECONDS)})
    now = utc_now_db()
    locked_until = getattr(user, "login_locked_until", None) if user else None
    if locked_until and locked_until > now:
        remaining = max(1, int((locked_until - now).total_seconds()))
        raise HTTPException(
            status_code=429,
            detail="登录尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(remaining)},
        )


def _record_failed_login(username: str) -> None:
    key = _login_key(username)
    now = time.monotonic()
    attempts = _prune_login_attempts(key, now)
    if key not in _failed_logins:
        for old_key in list(_failed_logins):
            _prune_login_attempts(old_key, now)
        if len(_failed_logins) >= MAX_FAILED_LOGIN_BUCKETS:
            oldest = min(_failed_logins, key=lambda k: _failed_logins[k][-1])
            _failed_logins.pop(oldest, None)
        _failed_logins[key] = attempts
    attempts.append(now)


def _clear_failed_logins(username: str) -> None:
    _failed_logins.pop(_login_key(username), None)


async def _record_account_login_failure(db: AsyncSession, user: User) -> None:
    """Persist an account lock so failures cannot be spread across workers."""
    now = utc_now_db()
    window_started = user.login_failed_window_started_at
    if not window_started or now - window_started >= timedelta(seconds=settings.AUTH_ACCOUNT_WINDOW_SECONDS):
        user.failed_login_count = 0
        user.login_failed_window_started_at = now
        user.login_locked_until = None
    user.failed_login_count = int(user.failed_login_count or 0) + 1
    if user.failed_login_count >= settings.AUTH_ACCOUNT_MAX_FAILURES:
        user.login_locked_until = now + timedelta(seconds=settings.AUTH_ACCOUNT_WINDOW_SECONDS)
    # The dependency rolls back on the 401 exception, so persist failure
    # state before raising it.
    await db.commit()


def _clear_account_login_failures(user: User) -> None:
    user.failed_login_count = 0
    user.login_failed_window_started_at = None
    user.login_locked_until = None


def _set_auth_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=is_secure_cookie_environment(),
        samesite="lax",
        max_age=settings.ACCESS_TOKEN_EXPIRE_HOURS * 3600,
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"


class RegisterRequest(BaseModel):
    username: str
    email: EmailStr
    password: str
    invite_code: str | None = None
    sign_in: bool = False


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


DESKTOP_CODE_TTL_SECONDS = 60


class DesktopCodeRequest(BaseModel):
    device_id: str | None = Field(default=None, max_length=64)


class DesktopCodeResponse(BaseModel):
    code: str
    expires_in: int
    deep_link: str


class DesktopExchangeRequest(BaseModel):
    code: str
    device_id: str | None = Field(default=None, max_length=64)


def _desktop_code_digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    is_active: bool
    created_at: str
    locale: Literal['zh-CN', 'en-US'] = 'zh-CN'
    is_admin: bool = False
    last_login_at: str | None = None
    email_verified: bool = False
    pending_email: str | None = None


class LocaleUpdateRequest(BaseModel):
    locale: Literal['zh-CN', 'en-US']


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=int(user.id), username=user.username, email=user.email,
        is_active=bool(user.is_active),
        created_at=to_utc_iso(user.created_at) if user.created_at else "",
        locale=user.locale or "zh-CN", is_admin=bool(user.is_admin),
        last_login_at=to_utc_iso(user.last_login_at) if user.last_login_at else None,
        email_verified=user.email_verified_at is not None,
        pending_email=user.pending_email,
    )


@router.post("/register", response_model=UserOut)
async def register(
    body: RegisterRequest, background_tasks: BackgroundTasks, response: Response,
    db: AsyncSession = Depends(get_db),
):
    username = validate_username(body.username)
    validate_new_password(body.password, username)
    # Avoid a long, held write transaction while bcrypt hashes the password.
    hashed = await run_in_threadpool(hash_password, body.password)
    try:
        await lock_account_writes(db)
        first_user = not bool(await db.scalar(select(User.id).limit(1)))
        mode, _ = await registration_mode(db)
        if not first_user and mode == "closed":
            raise HTTPException(403, "这个站点暂未开放注册，请联系管理员")
        invite_id = None
        if not first_user and mode == "invite":
            normalized_code = re.sub(r"[\s-]", "", body.invite_code or "")
            if len(normalized_code) != 12:
                raise HTTPException(400, "邀请码无效或已用完")
            invite = await db.scalar(select(InviteCode).where(
                InviteCode.code_hash == invite_digest(normalized_code)
            ).with_for_update())
            now = utc_now_db()
            if (not invite or invite.revoked_at or invite.expires_at <= now
                    or invite.used_count >= invite.max_uses):
                raise HTTPException(400, "邀请码无效或已用完")
            invite.used_count += 1
            invite_id = invite.id
        existing = await db.scalar(select(User.id).where(or_(
            User.username_key == username_key(username),
            func.lower(User.email) == str(body.email).lower(),
        )))
        if existing:
            raise HTTPException(400, "注册信息无法使用，请检查后重试")
        user = User(
            username=username, username_key=username_key(username),
            email=str(body.email).lower(), hashed_password=hashed,
            is_admin=first_user, invite_code_id=invite_id,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)
        await account_event(db, "user_registered", target_id=int(user.id))
        if body.sign_in:
            # Only the newly created account can receive a session. Existing
            # clients keep registration-only semantics and the usual login cap.
            user.last_login_at = utc_now_db()
            _set_auth_cookie(response, create_access_token(data={
                'sub': str(user.id), 'token_version': int(user.token_version or 0),
            }))
        # Provider defaults are optional and must not invalidate registration.
        try:
            from app.routers.ai_settings import seed_user_providers
            await seed_user_providers(db, user.id)
        except Exception:
            pass
        try:
            from app.services.understanding_runtime import ensure_default_understanding_preferences
            await ensure_default_understanding_preferences(db, int(user.id))
        except Exception:
            pass
        if mail_enabled():
            # Persist the registered user and token before the background mail
            # task starts; delivery errors must not undo a successful signup.
            token = await request_mail_token(db, user, "email_verify")
            if token is not None:
                subject, text_body, html_body = verify_email_template(
                    token, settings.EMAIL_VERIFY_TOKEN_HOURS, choose_locale(user))
                await db.commit()
                background_tasks.add_task(safe_send_mail, user.email, subject, text_body, html_body)
        return _user_out(user)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(400, "注册信息无法使用，请检查后重试") from exc


@router.post("/login", response_model=TokenResponse)
async def login(response: Response, form: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(User).where(
            func.lower(User.email) == form.username.strip().lower()
            if "@" in form.username else User.username_key == username_key(form.username)
        )
    )
    user = result.scalar_one_or_none()
    _ensure_login_not_throttled(form.username, user)
    user_id = int(user.id) if user else None
    password_hash = user.hashed_password if user else None
    # Release the read transaction/connection before the expensive bcrypt call.
    await db.rollback()
    password_matches = bool(password_hash) and await run_in_threadpool(
        verify_password, form.password, password_hash)
    user = None
    if user_id is not None:
        user = await db.scalar(select(User).where(User.id == user_id)
                               .with_for_update().execution_options(populate_existing=True))
    _ensure_login_not_throttled(form.username, user)
    # A concurrent password change must invalidate the earlier verification.
    password_matches = password_matches and user is not None and user.hashed_password == password_hash
    if not password_matches or not user.is_active:
        # Do not issue even a short-lived token to a disabled user, and never
        # reveal whether a matched credential belongs to a disabled account.
        if user and user.is_active:
            await _record_account_login_failure(db, user)
        else:
            _record_failed_login(form.username)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _clear_failed_logins(form.username)
    _clear_account_login_failures(user)
    user.last_login_at = utc_now_db()
    token = create_access_token(data={"sub": str(user.id), "token_version": int(user.token_version or 0)})
    _set_auth_cookie(response, token)
    return TokenResponse(access_token=token)


@router.post("/desktop/code", response_model=DesktopCodeResponse)
async def create_desktop_login_code(
    body: DesktopCodeRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """签发一次性端侧登录码；明文只在这里返回一次。"""
    device_id = ((body.device_id or "").strip() or None) if body else None
    code = secrets.token_urlsafe(32)
    now = utc_now_db()
    # 同一用户同一设备只保留最新未消费码，避免旧码被继续兑换。
    device_filter = (
        AuthDesktopCode.device_id.is_(None)
        if device_id is None else AuthDesktopCode.device_id == device_id
    )
    await db.execute(
        update(AuthDesktopCode).where(
            AuthDesktopCode.user_id == current_user.id,
            device_filter,
            AuthDesktopCode.consumed_at.is_(None),
        ).values(consumed_at=now)
    )
    db.add(AuthDesktopCode(
        user_id=int(current_user.id),
        code_hash=_desktop_code_digest(code),
        device_id=device_id,
        expires_at=now + timedelta(seconds=DESKTOP_CODE_TTL_SECONDS),
        created_at=now,
    ))
    await db.commit()
    return DesktopCodeResponse(
        code=code,
        expires_in=DESKTOP_CODE_TTL_SECONDS,
        deep_link=f"maieutor-thin://signin?code={code}",
    )


@router.post("/desktop/exchange", response_model=TokenResponse)
async def exchange_desktop_login_code(
    body: DesktopExchangeRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """公开兑换一次性登录码；并发下用条件更新保证只成功一次。"""
    invalid = HTTPException(status_code=401, detail="登录码无效或已过期")
    row = await db.scalar(select(AuthDesktopCode).where(
        AuthDesktopCode.code_hash == _desktop_code_digest(body.code)
    ))
    now = utc_now_db()
    if (
        row is None
        or row.consumed_at is not None
        or row.expires_at is None
        or to_db_utc(row.expires_at) <= now
    ):
        raise invalid
    requested_device = (body.device_id or "").strip() or None
    if row.device_id and requested_device and row.device_id != requested_device:
        raise invalid
    consumed = await db.execute(
        update(AuthDesktopCode).where(
            AuthDesktopCode.id == row.id,
            AuthDesktopCode.consumed_at.is_(None),
        ).values(consumed_at=now)
    )
    if consumed.rowcount != 1:
        raise invalid
    user = await db.scalar(select(User).where(
        User.id == row.user_id, User.is_active.is_(True)
    ))
    if user is None:
        raise invalid
    token = create_access_token(data={
        "sub": str(user.id), "token_version": int(user.token_version or 0)
    })
    _set_auth_cookie(response, token)
    await db.commit()
    return TokenResponse(access_token=token)


@router.post("/logout")
async def logout(
    response: Response,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Sign out only this JWT / browser; other devices remain signed in."""
    authorization = request.headers.get("authorization", "")
    token = (authorization[7:].strip() if authorization.lower().startswith("bearer ")
             else request.cookies.get(settings.AUTH_COOKIE_NAME, ""))
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        jti = payload.get("jti")
        expires_at = datetime.utcfromtimestamp(int(payload["exp"]))
    except (InvalidTokenError, TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=401, detail="登录状态已失效") from exc
    if jti:
        if len(str(jti)) > 64:
            raise HTTPException(status_code=400, detail="当前登录令牌的会话标识无效")
        # New tokens can be revoked server-side. Legacy tokens have no jti,
        # so we clear their cookie without attempting a revocation.
        await db.execute(delete(RevokedSessionToken).where(RevokedSessionToken.expires_at < utc_now_db()))
        db.add(RevokedSessionToken(user_id=current_user.id, jti=str(jti), expires_at=expires_at))
        await db.commit()
    response.delete_cookie(key=settings.AUTH_COOKIE_NAME, path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}


@router.post("/logout-all")
async def logout_all(
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Revoke all devices for account security, including bearer tokens."""
    ensure_not_locked_demo_account(current_user, "退出全部设备")
    current_user.token_version = int(current_user.token_version or 0) + 1
    await db.commit()
    response.delete_cookie(key=settings.AUTH_COOKIE_NAME, path="/")
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class ConfirmResetRequest(BaseModel):
    token: str
    new_password: str


class ChangeEmailRequest(BaseModel):
    current_password: str
    new_email: EmailStr


class EmailResetRequest(BaseModel):
    login: str


class VerifyEmailRequest(BaseModel):
    token: str


@router.post("/password-reset/request")
async def request_password_reset(
    body: EmailResetRequest, background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    if not mail_enabled():
        raise HTTPException(400, "这个站点没有开启邮件找回，请联系管理员")
    identifier = body.login.strip()
    if not identifier or len(identifier) > 250:
        return {"ok": True}
    query = (
        func.lower(User.email) == identifier.lower()
        if "@" in identifier
        else User.username_key == username_key(identifier)
    )
    await lock_account_writes(db)
    user = await db.scalar(select(User).where(query, User.is_active.is_(True)))
    # The exact same outward response must be returned for unknown and known
    # accounts, rate limited users and SMTP failures. Locked demo accounts
    # silently skip reset dispatch to prevent hijacking or email spam.
    if user and not is_locked_demo_account(user):
        token = await request_mail_token(db, user, "password_reset")
        if token:
            subject, text_body, html_body = password_reset_template(
                token, settings.EMAIL_RESET_TOKEN_MINUTES, choose_locale(user))
            await db.commit()
            background_tasks.add_task(safe_send_mail, user.email, subject, text_body, html_body)
    return {"ok": True}


@router.post("/email/verify/send")
async def send_email_verification(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    locale: str | None = Header(None, alias="X-Mnemox-Locale"),
):
    ensure_not_locked_demo_account(current_user, "发送邮箱验证邮件")
    if not mail_enabled():
        raise HTTPException(400, "这个站点没有开启邮件找回，请联系管理员")
    await lock_account_writes(db)
    user = await db.scalar(select(User).where(User.id == current_user.id).with_for_update())
    if user.email_verified_at is not None and not user.pending_email:
        raise HTTPException(400, "邮箱已经验证过了")
    purpose = "email_change" if user.pending_email else "email_verify"
    target = user.pending_email or user.email
    token = await request_mail_token(db, user, purpose, target_email=target)
    if token is None:
        raise HTTPException(429, "发送太频繁，请稍后再试")
    subject, text_body, html_body = verify_email_template(
        token, settings.EMAIL_VERIFY_TOKEN_HOURS, choose_locale(user, locale),
        change=purpose == "email_change")
    await db.commit()
    try:
        await send_mail(target, subject, text_body, html_body)
    except RuntimeError as exc:
        raise HTTPException(503, "邮件暂时发送失败，请稍后重试") from exc
    return {"ok": True}


@router.post("/email/verify/confirm")
async def confirm_email_verification(
    body: VerifyEmailRequest, db: AsyncSession = Depends(get_db),
):
    outcome, user = await consume_email_token(db, body.token)
    return {"status": outcome}


@router.delete("/email/pending")
async def cancel_pending_email(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "取消待验证邮箱")
    await lock_account_writes(db)
    user = await db.get(User, int(current_user.id))
    user.pending_email = None
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose == "email_change",
        AccountToken.used_at.is_(None),
    ).values(used_at=utc_now_db()))
    return {"ok": True}


@router.post("/email/change")
async def change_email(
    body: ChangeEmailRequest, background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "修改邮箱")
    # The same serial lock is shared with token confirm/reset operations.
    await lock_account_writes(db)
    user = await db.scalar(select(User).where(User.id == current_user.id).with_for_update())
    _ensure_login_not_throttled(user.username, user)
    if not await run_in_threadpool(verify_password, body.current_password, user.hashed_password):
        await _record_account_login_failure(db, user)
        raise HTTPException(400, "当前密码不正确")
    new_email = str(body.new_email).strip().lower()
    if user.email.lower() == new_email:
        raise HTTPException(400, "新邮箱和当前邮箱相同")
    if await db.scalar(select(User.id).where(func.lower(User.email) == new_email, User.id != user.id)):
        raise HTTPException(400, "这个邮箱无法使用")
    if mail_enabled():
        user.pending_email = new_email
        token = await request_mail_token(db, user, "email_change", target_email=new_email)
        if token is None:
            raise HTTPException(429, "发送太频繁，请稍后再试")
        await account_event(db, "email_change_requested",
                            actor_id=int(user.id), target_id=int(user.id))
        subject, text_body, html_body = verify_email_template(
            token, settings.EMAIL_VERIFY_TOKEN_HOURS, choose_locale(user), change=True)
        alert_subject, alert_text, alert_html = security_alert_template(
            choose_locale(user), reason="email")
        old_email = user.email
        await db.commit()
        # Protect the operation state even when SMTP is offline. New-address
        # confirmation is not granted until that mailbox owner opens the link.
        background_tasks.add_task(safe_send_mail, old_email, alert_subject, alert_text, alert_html)
        try:
            await send_mail(new_email, subject, text_body, html_body)
        except RuntimeError as exc:
            # A pending change is already persisted. When the new mailbox is
            # unreachable, still notify the old address: the background task
            # would otherwise never execute after an HTTP exception.
            await safe_send_mail(old_email, alert_subject, alert_text, alert_html)
            raise HTTPException(503, "邮件暂时发送失败，请稍后重试") from exc
        return {"status": "pending", "user": _user_out(user)}
    user.pending_email = None
    user.email_verified_at = None
    user.email = new_email
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose.in_(("email_change", "email_verify")),
        AccountToken.used_at.is_(None),
    ).values(used_at=utc_now_db()))
    await account_event(db, "email_changed", actor_id=int(user.id), target_id=int(user.id))
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(400, "这个邮箱无法使用") from exc
    return {"status": "changed", "user": _user_out(user)}


@router.post("/password")
async def change_password(
    body: ChangePasswordRequest, response: Response, background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "修改密码")
    await lock_account_writes(db)
    user = await db.scalar(select(User).where(User.id == current_user.id).with_for_update())
    _ensure_login_not_throttled(user.username, user)
    if not await run_in_threadpool(verify_password, body.current_password, user.hashed_password):
        await _record_account_login_failure(db, user)
        raise HTTPException(400, "当前密码不正确")
    validate_new_password(body.new_password, user.username)
    if await run_in_threadpool(verify_password, body.new_password, user.hashed_password):
        raise HTTPException(400, "新密码不能和当前密码相同")
    user.hashed_password = await run_in_threadpool(hash_password, body.new_password)
    user.password_changed_at = utc_now_db()
    user.token_version = int(user.token_version or 0) + 1
    _clear_account_login_failures(user)
    await db.execute(update(AccountToken).where(
        AccountToken.user_id == user.id,
        AccountToken.purpose == "password_reset",
        AccountToken.used_at.is_(None),
    ).values(used_at=utc_now_db()))
    await account_event(db, "password_changed", actor_id=int(user.id), target_id=int(user.id))
    if mail_enabled():
        subject, text_body, html_body = security_alert_template(choose_locale(user), reason="password")
        await db.commit()
        background_tasks.add_task(safe_send_mail, user.email, subject, text_body, html_body)
    _set_auth_cookie(response, create_access_token({
        "sub": str(user.id), "token_version": int(user.token_version)
    }))
    return {"ok": True}


class CheckResetRequest(BaseModel):
    token: str


@router.post("/password-reset/check")
async def check_reset_token_post(body: CheckResetRequest, db: AsyncSession = Depends(get_db)):
    # Body mode is preferred: reverse proxies may log GET query strings.
    return await check_reset_token(body.token, db)


@router.get("/password-reset/check")
async def check_reset_token(token: str, db: AsyncSession = Depends(get_db)):
    if not 20 <= len(token) <= 512:
        return {"valid": False}
    row = await db.scalar(select(AccountToken).where(
        AccountToken.token_hash == token_digest(token),
        AccountToken.purpose == "password_reset",
        AccountToken.used_at.is_(None),
        AccountToken.expires_at > utc_now_db(),
    ))
    if not row:
        return {"valid": False}
    user = await db.get(User, row.user_id)
    return {"valid": True, "username": user.username} if user and user.is_active else {"valid": False}


@router.post("/password-reset/confirm")
async def confirm_password_reset(body: ConfirmResetRequest, db: AsyncSession = Depends(get_db)):
    await reset_password_by_token(db, body.token, body.new_password)
    return {"ok": True}


@router.get("/me", response_model=UserOut)
async def get_me(current_user: User = Depends(get_current_user)):
    return _user_out(current_user)


@router.put('/locale', response_model=UserOut)
async def update_locale(
    body: LocaleUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Persist the language of this user's most recently chosen browser UI."""
    current_user.locale = body.locale
    await db.flush()
    return await get_me(current_user)
