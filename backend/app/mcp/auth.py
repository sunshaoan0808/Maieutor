"""Who is calling the MCP endpoint: an OAuth access token, a Maieutor session JWT, or the dev-only mode.

OAuth tokens carry the scopes the user granted; the session JWT and the development mode keep full
access for now and are to be retired once OAuth is verified with real clients.
"""
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.auth import get_user_from_token
from app.mcp.oauth import challenge, oauth_urls
from app.models.user import User
from app.services.oauth_service import ACCESS_PREFIX, SUPPORTED_SCOPES, authenticate_access_token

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
                    else:
                        user = await get_user_from_token(token, db)
                        user_id, auth = int(user.id), "session"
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
        state["mcp_scopes"] = grant.scopes if grant is not None else FULL_ACCESS
        await self.app(scope, receive, send)
