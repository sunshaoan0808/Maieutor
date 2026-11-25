"""OAuth 2.1 authorization server for MCP clients: public clients, PKCE S256, CIMD client ids.

Flush-only: the routers and the MCP middleware own the transactions. Consent request ids, codes and
tokens are random secrets of which only the sha256 is stored. A refresh token is single-use; presenting
a used one (or replaying a redeemed code) revokes the whole connection.
"""
import base64
import hashlib
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import func, select, update

from app.mcp.oauth_clients import ClientRejected, ClientResolver, ClientUnavailable, OAuthClient
from app.models.oauth import OAuthAuthorization, OAuthGrant, OAuthToken
from app.models.user import User
from app.utils.utc import to_utc_iso, utc_now_db

SCOPE_READ = "mnemox.read"
SCOPE_SYNC = "mnemox.sync"
SCOPE_WRITE = "mnemox.write"
SUPPORTED_SCOPES = (SCOPE_READ, SCOPE_SYNC, SCOPE_WRITE)
SCOPE_DESCRIPTIONS = {
    SCOPE_READ: "读取你的学习资料、笔记、记忆和学习状态",
    SCOPE_SYNC: "把 ChatGPT 聊天同步到启问，并按你的设置沉淀为待确认的学习记忆",
    SCOPE_WRITE: "写入 Anki 记忆卡、真实错题及待确认学习路线草案",
}
LIFETIME_DAYS_OPTIONS = (7, 30, 90)
DEFAULT_LIFETIME_DAYS = 30
REQUEST_TTL = timedelta(minutes=10)
CODE_TTL = timedelta(minutes=5)
# Writing last_used_at on every MCP call would turn each read into a write.
LAST_USED_RESOLUTION = timedelta(minutes=5)
ACCESS_PREFIX, REFRESH_PREFIX, CODE_PREFIX = "mnx_at_", "mnx_rt_", "mnx_ac_"
MAX_STATE_LENGTH = 1000
_PKCE_VALUE = re.compile(r"[A-Za-z0-9\-._~]{43,128}")
_BINDING_VALUE = re.compile(r"[A-Za-z0-9_-]{43}")


class OAuthError(Exception):
    """An RFC 6749 error for the token or revocation endpoint."""

    def __init__(self, error: str, description: str, status: int = 400):
        super().__init__(description)
        self.error, self.description, self.status = error, description, status


class AuthorizeShownError(Exception):
    """Authorization error shown to the person in the browser: the redirect URI cannot be trusted yet."""

    def __init__(self, error: str, description: str):
        super().__init__(description)
        self.error, self.description = error, description


class AuthorizeRedirectError(Exception):
    """Authorization error returned to the client's verified redirect URI."""

    def __init__(self, redirect_uri: str, state: str | None, error: str, description: str):
        super().__init__(description)
        self.redirect_uri, self.state, self.error, self.description = redirect_uri, state, error, description


@dataclass(frozen=True)
class AuthorizationRequest:
    client: OAuthClient
    redirect_uri: str
    state: str | None
    code_challenge: str
    scopes: tuple[str, ...]
    resource: str


@dataclass(frozen=True)
class AccessGrant:
    user_id: int
    grant_id: int
    scopes: frozenset[str]


def secret_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def browser_binding(existing: str | None) -> str:
    """The value of the cookie tying consent requests to the browser that opened them."""
    return existing if isinstance(existing, str) and _BINDING_VALUE.fullmatch(existing) else secrets.token_urlsafe(32)


def _s256(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode().rstrip("=")


def canonical_resource(value: str) -> str:
    """RFC 8707 comparison form: lowercase scheme and host, no trailing slash, no fragment."""
    parts = urlsplit(value.strip())
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), parts.query, ""))


def granted_scopes(requested: str | None) -> tuple[str, ...]:
    """Legacy read/sync default; importing learning data requires explicit write consent."""
    if requested is None or not requested.strip():
        return (SCOPE_READ, SCOPE_SYNC)
    names = set(requested.split())
    return tuple(scope for scope in SUPPORTED_SCOPES if scope in names)


def redirect_with(redirect_uri: str, **params: str | None) -> str:
    parts = urlsplit(redirect_uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [(key, value) for key, value in params.items() if value is not None]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


async def check_authorization_request(
    params: Mapping[str, str], *, resolver: ClientResolver, resource: str,
) -> AuthorizationRequest:
    client_id = params.get("client_id")
    if not client_id:
        raise AuthorizeShownError("invalid_request", "client_id is required")
    try:
        client = await resolver.resolve(client_id)
    except ClientRejected as exc:
        raise AuthorizeShownError("unauthorized_client", str(exc)) from exc
    except ClientUnavailable as exc:
        raise AuthorizeShownError("temporarily_unavailable", str(exc)) from exc
    redirect_uri = params.get("redirect_uri") or (client.redirect_uris[0] if len(client.redirect_uris) == 1 else None)
    if redirect_uri is None:
        raise AuthorizeShownError("invalid_request", "redirect_uri is required")
    if redirect_uri not in client.redirect_uris:
        raise AuthorizeShownError("invalid_request", "redirect_uri is not registered for this client")

    state = params.get("state")
    if state is not None and len(state) > MAX_STATE_LENGTH:
        raise AuthorizeRedirectError(redirect_uri, None, "invalid_request", "state is too long")

    def reject(error: str, description: str):
        return AuthorizeRedirectError(redirect_uri, state, error, description)

    if params.get("response_type") != "code":
        raise reject("unsupported_response_type", "Only response_type=code is supported")
    if params.get("code_challenge_method") != "S256" or not _PKCE_VALUE.fullmatch(params.get("code_challenge") or ""):
        raise reject("invalid_request", "PKCE with code_challenge_method=S256 is required")
    requested_resource = params.get("resource")
    if requested_resource is not None and canonical_resource(requested_resource) != canonical_resource(resource):
        raise reject("invalid_target", "resource must be this Maieutor MCP server")
    scopes = granted_scopes(params.get("scope"))
    if not scopes:
        raise reject("invalid_scope", "None of the requested scopes is supported")
    return AuthorizationRequest(
        client=client, redirect_uri=redirect_uri, state=state, code_challenge=params["code_challenge"],
        scopes=scopes, resource=canonical_resource(resource),
    )


async def create_authorization_request(db, request: AuthorizationRequest, *, binding: str) -> str:
    request_id = secrets.token_urlsafe(32)
    now = utc_now_db()
    db.add(OAuthAuthorization(
        request_hash=secret_hash(request_id), binding_hash=secret_hash(binding), client_id=request.client.client_id,
        client_name=request.client.client_name, redirect_uri=request.redirect_uri, state=request.state,
        code_challenge=request.code_challenge, scopes=" ".join(request.scopes), resource=request.resource,
        status="pending", created_at=now, expires_at=now + REQUEST_TTL,
    ))
    await db.flush()
    return request_id


async def pending_authorization(db, request_id: str, binding: str | None) -> OAuthAuthorization | None:
    """A still-open consent request, visible only to the browser that opened the authorize URL."""
    if not binding:
        return None
    row = await db.scalar(select(OAuthAuthorization).where(OAuthAuthorization.request_hash == secret_hash(request_id)))
    if (row is None or row.status != "pending" or row.expires_at <= utc_now_db()
            or not secrets.compare_digest(row.binding_hash, secret_hash(binding))):
        return None
    return row


def describe_authorization(row: OAuthAuthorization, user: User) -> dict:
    """What the consent page shows: who is asking, for which account, with which permissions."""
    return {
        "client": {"id": row.client_id, "name": row.client_name, "host": urlsplit(row.client_id).hostname},
        "redirect_host": urlsplit(row.redirect_uri).hostname,
        "scopes": [{"scope": scope, "description": SCOPE_DESCRIPTIONS[scope]} for scope in row.scopes.split()],
        "account": {"id": user.id, "username": user.username},
        "expires_at": to_utc_iso(row.expires_at),
        "lifetime_days_options": list(LIFETIME_DAYS_OPTIONS),
        "default_lifetime_days": DEFAULT_LIFETIME_DAYS,
    }


async def decide_authorization(
    db, request_id: str, *, binding: str | None, user_id: int, approve: bool, lifetime_days: int, issuer: str,
) -> str | None:
    """Record the user's decision once; returns where the browser goes next, or None if no longer pending."""
    row = await pending_authorization(db, request_id, binding)
    if row is None:
        return None
    if approve:
        if lifetime_days not in LIFETIME_DAYS_OPTIONS:
            raise ValueError("unsupported connection lifetime")
        code = CODE_PREFIX + secrets.token_urlsafe(32)
        values = {"status": "approved", "user_id": user_id, "lifetime_days": lifetime_days,
                  "code_hash": secret_hash(code), "expires_at": utc_now_db() + CODE_TTL}
        params = {"code": code, "state": row.state, "iss": issuer}
    else:
        values = {"status": "denied", "user_id": user_id}
        params = {"error": "access_denied", "error_description": "The user declined the connection",
                  "state": row.state, "iss": issuer}
    claimed = await db.execute(
        update(OAuthAuthorization)
        .where(OAuthAuthorization.id == row.id, OAuthAuthorization.status == "pending")
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        return None
    return redirect_with(row.redirect_uri, **params)


async def _issue_tokens(db, grant: OAuthGrant, scopes: str, now: datetime, access_ttl: timedelta) -> dict:
    access, refresh = ACCESS_PREFIX + secrets.token_urlsafe(32), REFRESH_PREFIX + secrets.token_urlsafe(32)
    db.add_all([
        OAuthToken(grant_id=grant.id, kind="access", token_hash=secret_hash(access), scopes=scopes,
                   created_at=now, expires_at=now + access_ttl),
        OAuthToken(grant_id=grant.id, kind="refresh", token_hash=secret_hash(refresh), scopes=grant.scopes,
                   created_at=now, expires_at=now + timedelta(days=grant.lifetime_days)),
    ])
    await db.flush()
    return {"access_token": access, "token_type": "Bearer", "expires_in": int(access_ttl.total_seconds()),
            "refresh_token": refresh, "scope": scopes}


async def revoke_grant(db, grant_id: int, *, reason: str) -> None:
    now = utc_now_db()
    await db.execute(
        update(OAuthGrant).where(OAuthGrant.id == grant_id, OAuthGrant.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason).execution_options(synchronize_session=False)
    )
    await db.execute(
        update(OAuthToken).where(OAuthToken.grant_id == grant_id, OAuthToken.revoked_at.is_(None))
        .values(revoked_at=now).execution_options(synchronize_session=False)
    )


async def _active_user(db, user_id: int) -> bool:
    user = await db.get(User, user_id)
    return user is not None and bool(user.is_active)


async def exchange_code(
    db, *, code: str | None, client_id: str, redirect_uri: str | None, code_verifier: str | None,
    resource: str | None, access_ttl: timedelta,
) -> dict:
    if not code or not redirect_uri or not code_verifier:
        raise OAuthError("invalid_request", "code, redirect_uri and code_verifier are required")
    row = await db.scalar(select(OAuthAuthorization).where(OAuthAuthorization.code_hash == secret_hash(code)))
    if row is None:
        raise OAuthError("invalid_grant", "Unknown authorization code")
    if row.status == "used":
        # RFC 6749 §4.1.2: a code presented twice revokes what it already issued.
        if row.grant_id is not None:
            await revoke_grant(db, row.grant_id, reason="code_replay")
        raise OAuthError("invalid_grant", "Authorization code was already used")
    if row.status != "approved" or row.expires_at <= utc_now_db():
        raise OAuthError("invalid_grant", "Authorization code expired")
    if row.client_id != client_id or row.redirect_uri != redirect_uri:
        raise OAuthError("invalid_grant", "Authorization code was issued for another client or redirect_uri")
    if not _PKCE_VALUE.fullmatch(code_verifier) or not secrets.compare_digest(_s256(code_verifier), row.code_challenge):
        raise OAuthError("invalid_grant", "PKCE verification failed")
    if resource is not None and canonical_resource(resource) != row.resource:
        raise OAuthError("invalid_target", "resource does not match the authorization request")
    if not await _active_user(db, row.user_id):
        raise OAuthError("invalid_grant", "The Maieutor account is not active")
    claimed = await db.execute(
        update(OAuthAuthorization)
        .where(OAuthAuthorization.id == row.id, OAuthAuthorization.status == "approved")
        .values(status="used").execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise OAuthError("invalid_grant", "Authorization code was already used")
    now = utc_now_db()
    grant = OAuthGrant(
        user_id=row.user_id, client_id=row.client_id, client_name=row.client_name, scopes=row.scopes,
        resource=row.resource, lifetime_days=row.lifetime_days, created_at=now, last_used_at=now,
    )
    db.add(grant)
    await db.flush()
    await db.execute(
        update(OAuthAuthorization).where(OAuthAuthorization.id == row.id)
        .values(grant_id=grant.id).execution_options(synchronize_session=False)
    )
    return await _issue_tokens(db, grant, grant.scopes, now, access_ttl)


async def refresh_tokens(
    db, *, refresh_token: str | None, client_id: str, scope: str | None, resource: str | None,
    access_ttl: timedelta,
) -> dict:
    if not refresh_token:
        raise OAuthError("invalid_request", "refresh_token is required")
    token = await db.scalar(select(OAuthToken).where(
        OAuthToken.token_hash == secret_hash(refresh_token), OAuthToken.kind == "refresh",
    ))
    grant = await db.get(OAuthGrant, token.grant_id) if token is not None else None
    if token is None or grant is None or grant.client_id != client_id:
        raise OAuthError("invalid_grant", "Unknown refresh token")
    if grant.revoked_at is not None or token.revoked_at is not None:
        raise OAuthError("invalid_grant", "The connection was revoked")
    if token.used_at is not None:
        await revoke_grant(db, grant.id, reason="refresh_reuse")
        raise OAuthError("invalid_grant", "Refresh token was already used; the connection was revoked")
    now = utc_now_db()
    if token.expires_at <= now:
        raise OAuthError("invalid_grant", "The connection expired; link Maieutor again")
    if resource is not None and canonical_resource(resource) != grant.resource:
        raise OAuthError("invalid_target", "resource does not match the connection")
    scopes = grant.scopes
    if scope is not None and scope.strip():
        requested = set(scope.split())
        if not requested <= set(grant.scopes.split()):
            raise OAuthError("invalid_scope", "A refresh cannot add scopes")
        scopes = " ".join(s for s in SUPPORTED_SCOPES if s in requested)
    if not await _active_user(db, grant.user_id):
        raise OAuthError("invalid_grant", "The Maieutor account is not active")
    claimed = await db.execute(
        update(OAuthToken).where(OAuthToken.id == token.id, OAuthToken.used_at.is_(None))
        .values(used_at=now).execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        await revoke_grant(db, grant.id, reason="refresh_reuse")
        raise OAuthError("invalid_grant", "Refresh token was already used; the connection was revoked")
    await db.execute(
        update(OAuthGrant).where(OAuthGrant.id == grant.id).values(last_used_at=now)
        .execution_options(synchronize_session=False)
    )
    return await _issue_tokens(db, grant, scopes, now, access_ttl)


async def revoke_token(db, *, token: str, client_id: str) -> None:
    """RFC 7009: revoking either token ends the connection; unknown tokens are not an error."""
    row = await db.scalar(select(OAuthToken).where(OAuthToken.token_hash == secret_hash(token)))
    if row is None:
        return
    grant = await db.get(OAuthGrant, row.grant_id)
    if grant is not None and grant.client_id == client_id:
        await revoke_grant(db, grant.id, reason="client")


async def authenticate_access_token(db, token: str, *, resource: str) -> AccessGrant | None:
    if not token.startswith(ACCESS_PREFIX):
        return None
    found = (await db.execute(
        select(OAuthToken, OAuthGrant, User)
        .join(OAuthGrant, OAuthGrant.id == OAuthToken.grant_id)
        .join(User, User.id == OAuthGrant.user_id)
        .where(OAuthToken.token_hash == secret_hash(token), OAuthToken.kind == "access")
    )).first()
    if found is None:
        return None
    access, grant, user = found
    now = utc_now_db()
    if (access.revoked_at is not None or access.expires_at <= now or grant.revoked_at is not None
            or not user.is_active or grant.resource != canonical_resource(resource)):
        return None
    if now - grant.last_used_at >= LAST_USED_RESOLUTION:
        await db.execute(
            update(OAuthGrant).where(OAuthGrant.id == grant.id).values(last_used_at=now)
            .execution_options(synchronize_session=False)
        )
    return AccessGrant(user_id=int(user.id), grant_id=int(grant.id), scopes=frozenset(access.scopes.split()))


def _grant_view(grant: OAuthGrant, expires_at: datetime | None) -> dict:
    return {
        "id": grant.id,
        "client": {"id": grant.client_id, "name": grant.client_name, "host": urlsplit(grant.client_id).hostname},
        "scopes": [{"scope": scope, "description": SCOPE_DESCRIPTIONS.get(scope, scope)} for scope in grant.scopes.split()],
        "lifetime_days": grant.lifetime_days,
        "created_at": to_utc_iso(grant.created_at),
        "last_used_at": to_utc_iso(grant.last_used_at),
        # The connection lapses when its newest refresh token expires unused.
        "expires_at": to_utc_iso(expires_at) if expires_at else None,
    }


async def _connection_expiry(db, grant_id: int) -> datetime | None:
    return await db.scalar(select(func.max(OAuthToken.expires_at)).where(
        OAuthToken.grant_id == grant_id, OAuthToken.kind == "refresh",
        OAuthToken.used_at.is_(None), OAuthToken.revoked_at.is_(None),
    ))


async def list_grants(db, user_id: int) -> list[dict]:
    grants = (await db.scalars(select(OAuthGrant).where(
        OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None),
    ).order_by(OAuthGrant.created_at.desc(), OAuthGrant.id.desc()))).all()
    now = utc_now_db()
    views = []
    for grant in grants:
        expires_at = await _connection_expiry(db, grant.id)
        if expires_at is not None and expires_at > now:
            views.append(_grant_view(grant, expires_at))
    return views


async def _owned_active_grant(db, user_id: int, grant_id: int) -> OAuthGrant | None:
    return await db.scalar(select(OAuthGrant).where(
        OAuthGrant.id == grant_id, OAuthGrant.user_id == user_id, OAuthGrant.revoked_at.is_(None),
    ))


async def set_grant_lifetime(db, *, user_id: int, grant_id: int, lifetime_days: int) -> dict | None:
    if lifetime_days not in LIFETIME_DAYS_OPTIONS:
        raise ValueError("unsupported connection lifetime")
    grant = await _owned_active_grant(db, user_id, grant_id)
    if grant is None:
        return None
    grant.lifetime_days = lifetime_days
    active_refresh = (await db.scalars(select(OAuthToken).where(
        OAuthToken.grant_id == grant.id, OAuthToken.kind == "refresh",
        OAuthToken.used_at.is_(None), OAuthToken.revoked_at.is_(None),
    ))).all()
    for token in active_refresh:
        token.expires_at = token.created_at + timedelta(days=lifetime_days)
    await db.flush()
    return _grant_view(grant, await _connection_expiry(db, grant.id))


async def revoke_user_grant(db, *, user_id: int, grant_id: int) -> bool:
    grant = await _owned_active_grant(db, user_id, grant_id)
    if grant is None:
        return False
    await revoke_grant(db, grant.id, reason="user")
    return True
