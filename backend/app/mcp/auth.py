"""MCP identity: OAuth, revocable personal bearer tokens, or gated development mode.

Ordinary Mnemox session JWTs are not MCP credentials. Both production token types
carry explicit scopes and authenticate an active user on every request.
"""
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.mcp.oauth import challenge, oauth_urls
from app.models.user import User
from app.services.oauth_service import ACCESS_PREFIX, SUPPORTED_SCOPES, SCOPE_SYNC, SCOPE_WRITE, authenticate_access_token
from app.services.personal_access_token_service import (
    PERSONAL_TOKEN_PREFIX, authenticate_personal_token,
)

FULL_ACCESS = frozenset(SUPPORTED_SCOPES)


async def validate_development_identity(config, session_factory):
    # Revalidate here as well as in Settings, including programmatically-built configs.
    config.validate_mcp_settings()
    if config.MCP_DEV_NO_AUTH:
        async with session_factory() as db:
            user = await db.get(User, config.MCP_DEV_USER_ID)
            if user is None or not user.is_active:
                raise ValueError("MCP_DEV_USER_ID must identify an existing active user")


class MCPIdentityMiddleware:
    def __init__(self, app, *, config, session_factory):
        self.app, self.config, self.session_factory = app, config, session_factory
        self.oauth = oauth_urls(config)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope)
        token_presented = False
        grant = None
        personal_scopes = None
        try:
            async with self.session_factory() as db:
                if self.config.MCP_DEV_NO_AUTH:
                    self.config.validate_mcp_settings()
                    user = await db.get(User, self.config.MCP_DEV_USER_ID)
                    if user is None or not user.is_active:
                        raise HTTPException(401, "Development MCP user is unavailable")
                    user_id, auth = int(user.id), "dev"
                else:
                    authorization = request.headers.get("authorization", "")
                    scheme, _, token = authorization.partition(" ")
                    token = token.strip()
                    if scheme.lower() != "bearer" or not token:
                        raise HTTPException(401, "Bearer token required")
                    token_presented = True
                    if self.oauth is not None and token.startswith(ACCESS_PREFIX):
                        grant = await authenticate_access_token(db, token, resource=self.oauth.resource)
                        if grant is None:
                            raise HTTPException(401, "Invalid or expired access token")
                        await db.commit()  # keeps the throttled last_used_at
                        user_id, auth = grant.user_id, "oauth"
                    elif token.startswith(PERSONAL_TOKEN_PREFIX):
                        personal = await authenticate_personal_token(db, token)
                        if personal is None:
                            raise HTTPException(401, "Invalid, revoked or expired personal token")
                        await db.commit()  # persists throttled last_used_at
                        user_id, auth = personal.user_id, "personal"
                        personal_scopes = personal.scopes
                    else:
                        raise HTTPException(401, "MCP requires an OAuth access token or personal access token")
                expected = request.headers.get("X-Mnemox-User-Id")
                if expected is not None and expected != str(user_id):
                    raise HTTPException(409, "Session user mismatch")
        except (HTTPException, ValueError, TypeError) as exc:
            status = exc.status_code if isinstance(exc, HTTPException) else 401
            if self.oauth is not None:
                www_authenticate = challenge(self.oauth, error="invalid_token" if token_presented else None)
            else:
                www_authenticate = "Bearer"
            await JSONResponse({"detail": "MCP authentication failed"}, status_code=status,
                headers={"WWW-Authenticate": www_authenticate})(scope, receive, send)
            return
        # The SDK forwards the HTTP Request with each stateless tool call.
        state = scope.setdefault("state", {})
        state["mcp_user_id"] = user_id
        state["mcp_auth"] = auth
        state["mcp_grant_id"] = grant.grant_id if grant is not None else None
        scopes = grant.scopes if grant is not None else personal_scopes if personal_scopes is not None else FULL_ACCESS
        # A client may voluntarily narrow its granted scopes per request.
        # DSH's model-facing bridge ALWAYS uses this header: the model cannot
        # upload chats even if the token also permits explicit plugin sync.
        if request.headers.get('x-mnemox-read-only') == '1':
            scopes = frozenset(scopes) - {SCOPE_SYNC, SCOPE_WRITE}
        state["mcp_scopes"] = scopes
        await self.app(scope, receive, send)
