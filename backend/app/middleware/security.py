"""Production-facing safety middleware."""
from __future__ import annotations

import time
import re
import os
import ipaddress
import weakref
import jwt
from jwt import InvalidTokenError
from collections import defaultdict, deque
from typing import Deque

from fastapi import Request
from starlette.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings

# Token exchange and revocation share the stricter login budget.
_OAUTH_CREDENTIAL_PATHS = frozenset({"/api/oauth/token"})
_AUTH_CREDENTIAL_PATHS = frozenset({
    "/api/auth/login", "/api/auth/register", "/api/auth/password-reset/check",
    "/api/auth/password-reset/confirm", "/api/auth/password-reset/request",
    "/api/auth/email/verify/confirm", "/api/system/demo-prefill",
})
_DEMO_AI_PREFIXES = ("/api/chat", "/api/side-threads")


def _signed_session_identity(request: Request) -> tuple[str | None, str | None]:
    """Never trust caller-provided user IDs; verify the signed session token."""
    token = request.cookies.get(settings.AUTH_COOKIE_NAME) or ""
    authorization = request.headers.get("authorization", "")
    if not token and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        return None, None
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        user_id = payload.get("sub")
        username = str(payload.get("username") or "").strip().casefold() or None
        if user_id is not None and str(user_id).isdigit():
            return str(user_id), username
    except (InvalidTokenError, ValueError, TypeError):
        pass
    return None, None


def _signed_session_user_id(request: Request) -> str | None:
    uid, _ = _signed_session_identity(request)
    return uid



def _is_production() -> bool:
    return settings.ENVIRONMENT.lower() in {"prod", "production"} or bool(os.environ.get("DB_PASSWORD"))


_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (
        b"content-security-policy",
        b"default-src 'self'; base-uri 'self'; frame-ancestors 'none'; "
        b"frame-src 'self' blob:; form-action 'self'; object-src 'none'; script-src 'self'; "
        b"style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; "
        b"font-src 'self' data:; connect-src 'self' https:; "
        b"worker-src 'self' blob:; manifest-src 'self'",
    ),
)
_HSTS_HEADER: tuple[bytes, bytes] = (
    b"strict-transport-security",
    b"max-age=31536000; includeSubDomains",
)


class SecurityHeadersMiddleware:
    """Pure ASGI security-headers wrapper without BaseHTTPMiddleware buffering."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", ()))
                existing = {name.lower() for name, _ in raw_headers}
                for name, value in _SECURITY_HEADERS:
                    if name not in existing:
                        raw_headers.append((name, value))
                if _is_production() and _HSTS_HEADER[0] not in existing:
                    raw_headers.append(_HSTS_HEADER)
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class _RequestBodyTooLarge(HTTPException):
    """HTTPException survives FastAPI's body-parser exception handling."""


class RequestSizeLimitMiddleware:
    """Count incoming ASGI bytes lazily, without buffering bodies or SSE."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        limit_mb = settings.MAX_REQUEST_BODY_MB
        if request.url.path in {"/api/materials/upload", "/api/materials/upload-archive"}:
            # Routes enforce exact file limits; reserve multipart overhead here.
            limit_mb = settings.MATERIAL_UPLOAD_MAX_MB + 5
        elif request.url.path in {
            "/api/images/upload", "/api/images/upload-background", "/api/images/upload-batch",
        } or re.fullmatch(r"/api/materials/\d+/assets", request.url.path):
            limit_mb = settings.IMAGE_UPLOAD_MAX_MB + 5
        if limit_mb <= 0:
            await self.app(scope, receive, send)
            return
        limit = limit_mb * 1024 * 1024
        detail = f"请求体超过限制 ({limit_mb}MB)"
        try:
            declared_size = int(request.headers.get("content-length", "0"))
        except ValueError:
            declared_size = 0
        if declared_size > limit:
            await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)
            return

        total = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal total
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > limit:
                    raise _RequestBodyTooLarge(status_code=413, detail=detail)
            return message

        async def tracked_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLarge:
            # FastAPI normally handles this exception itself. Bare ASGI apps
            # propagate it here; never start a second response after SSE starts.
            if response_started:
                raise
            await JSONResponse(status_code=413, content={"detail": detail})(scope, receive, send)


class RateLimitMiddleware:
    """Pure ASGI sliding-window rate limiter; avoids BaseHTTPMiddleware stream overhead."""

    # Instances are ASGI-built, so keep a weak registry for test isolation.
    _instances: "weakref.WeakSet[RateLimitMiddleware]" = weakref.WeakSet()

    def __init__(self, app: ASGIApp):
        self.app = app
        self._hits: dict[str, Deque[float]] = defaultdict(deque)
        self._last_cleanup = 0.0
        RateLimitMiddleware._instances.add(self)

    def _cleanup_expired_buckets(self, now: float) -> None:
        if now - self._last_cleanup < 60 and len(self._hits) < settings.RATE_LIMIT_MAX_BUCKETS:
            return
        self._last_cleanup = now
        for bucket, window in list(self._hits.items()):
            while window and now - window[0] > 60:
                window.popleft()
            if not window:
                self._hits.pop(bucket, None)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        enabled = settings.RATE_LIMIT_ENABLED or _is_production()
        if (
            not enabled
            or request.url.path in {"/health", "/"}
            or (
                request.method == "OPTIONS"
                and "origin" in request.headers
                and "access-control-request-method" in request.headers
            )
        ):
            await self.app(scope, receive, send)
            return

        now = time.monotonic()
        self._cleanup_expired_buckets(now)
        client = get_request_client_ip(request)
        path = request.url.path
        credential_path = path in _AUTH_CREDENTIAL_PATHS or path in _OAUTH_CREDENTIAL_PATHS
        signed_user, signed_username = (None, None) if credential_path else _signed_session_identity(request)
        locked_demos = {
            item.strip().casefold()
            for item in str(getattr(settings, "LOCKED_DEMO_USERNAMES", "") or "").split(",")
            if item.strip()
        }
        is_demo_ai_call = (
            bool(signed_username and signed_username in locked_demos)
            and request.method == "POST"
            and any(path == prefix or path.startswith(f"{prefix}/") for prefix in _DEMO_AI_PREFIXES)
        )
        if credential_path:
            bucket, limit = f"{client}:auth", settings.AUTH_RATE_LIMIT_PER_MINUTE
        elif is_demo_ai_call:
            bucket, limit = f"{client}:demo_ai", settings.DEMO_AI_RATE_LIMIT_PER_MINUTE
        elif signed_user:
            bucket, limit = f"user:{signed_user}:api", settings.USER_RATE_LIMIT_PER_MINUTE
        else:
            bucket, limit = f"{client}:api", settings.RATE_LIMIT_PER_MINUTE
        if bucket not in self._hits and len(self._hits) >= settings.RATE_LIMIT_MAX_BUCKETS:
            await JSONResponse(
                status_code=429,
                content={"detail": "请求过于频繁，请稍后再试"},
                headers={"Retry-After": "60"},
            )(scope, receive, send)
            return
        window = self._hits[bucket]
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= limit:
            await JSONResponse(
                status_code=429,
                content={"detail": "请求过于频繁，请稍后再试"},
                headers={"Retry-After": "60"},
            )(scope, receive, send)
            return
        window.append(now)
        await self.app(scope, receive, send)


def _normalized_ip(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        return None


_FORWARDING_HEADERS = ("forwarded", "x-forwarded-for", "x-real-ip", "cf-connecting-ip", "true-client-ip")


def is_local_request(request: Request) -> bool:
    """Return whether the caller is on this machine, not relayed by a proxy.

    A tunnel or reverse proxy on the same host also connects from loopback,
    so any forwarding header disqualifies the request.
    """
    direct = _normalized_ip(request.client.host if request.client else None)
    if direct is None or not ipaddress.ip_address(direct).is_loopback:
        return False
    return not any(request.headers.get(name) for name in _FORWARDING_HEADERS)


def get_request_client_ip(request: Request) -> str:
    """Return the actual client IP only when the deployment opted into proxies.

    `X-Forwarded-For` is user-controlled on a directly reachable backend, so
    it must never be consumed unless the deployment explicitly says that the
    backend is behind a fixed number of trusted reverse proxies.
    """
    direct = _normalized_ip(request.client.host if request.client else None) or "unknown"
    hops = int(settings.TRUSTED_PROXY_HOPS or 0)
    if not settings.TRUST_PROXY_HEADERS or hops < 1:
        return direct

    forwarded = [
        candidate
        for candidate in (_normalized_ip(part) for part in request.headers.get("x-forwarded-for", "").split(","))
        if candidate is not None
    ]
    if len(forwarded) < hops:
        return direct
    return forwarded[-hops]


def reset_rate_limit_state() -> None:
    """Drop every live limiter's sliding windows (test isolation helper)."""
    for instance in list(RateLimitMiddleware._instances):
        instance._hits.clear()
        instance._last_cleanup = 0.0
