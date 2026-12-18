"""OAuth endpoints for MCP clients, plus the consent and connected-apps API used by the Mnemox web app.

Protocol errors are returned (not raised) so that writes made before them, such as revoking a
connection after a replayed code, are still committed by get_db.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.mcp.oauth import authorization_server_metadata, protected_resource_metadata
from app.models.user import User
from app.services import oauth_service
from app.utils.demo_guard import ensure_not_locked_demo_account

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
METADATA_CACHE = {"Cache-Control": "public, max-age=300"}
CONSENT_PATH = "/oauth/consent"
BINDING_COOKIE = "mnemox_oauth_binding"
REQUEST_GONE = "授权请求不存在或已过期，请回到 ChatGPT 重新连接启问"
GRANT_GONE = "这个连接不存在或已经断开"

well_known = APIRouter()
router = APIRouter()


def _server(request: Request):
    return request.app.state.oauth


def _repeated(params) -> list[str]:
    return sorted({key for key in params.keys() if len(params.getlist(key)) > 1})


def _text(form, key: str) -> str | None:
    value = form.get(key)
    return value if isinstance(value, str) else None


def _oauth_error(exc: oauth_service.OAuthError) -> JSONResponse:
    return JSONResponse({"error": exc.error, "error_description": exc.description},
                        status_code=exc.status, headers=NO_STORE)


@well_known.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@well_known.get("/.well-known/oauth-protected-resource/api/mcp", include_in_schema=False)
async def resource_metadata(request: Request):
    return JSONResponse(protected_resource_metadata(_server(request).urls), headers=METADATA_CACHE)


@well_known.get("/.well-known/oauth-authorization-server", include_in_schema=False)
async def server_metadata(request: Request):
    return JSONResponse(authorization_server_metadata(_server(request).urls), headers=METADATA_CACHE)


@router.get("/authorize", include_in_schema=False)
async def authorize(request: Request, db: AsyncSession = Depends(get_db)):
    server = _server(request)
    query = request.query_params
    try:
        repeated = _repeated(query)
        if repeated:
            raise oauth_service.AuthorizeShownError("invalid_request", "Repeated parameters: " + ", ".join(repeated))
        checked = await oauth_service.check_authorization_request(
            dict(query), resolver=server.resolver, resource=server.urls.resource,
        )
    except oauth_service.AuthorizeShownError as exc:
        return JSONResponse({"error": exc.error, "error_description": exc.description},
                            status_code=400, headers=NO_STORE)
    except oauth_service.AuthorizeRedirectError as exc:
        location = oauth_service.redirect_with(
            exc.redirect_uri, error=exc.error, error_description=exc.description, state=exc.state,
            iss=server.urls.issuer,
        )
        return RedirectResponse(location, status_code=302, headers=NO_STORE)
    binding = oauth_service.browser_binding(request.cookies.get(BINDING_COOKIE))
    request_id = await oauth_service.create_authorization_request(db, checked, binding=binding)
    response = RedirectResponse(f"{CONSENT_PATH}?request={request_id}", status_code=302, headers=NO_STORE)
    # A consent link opened in another browser (sent by someone, or read from a log) cannot be approved.
    response.set_cookie(
        BINDING_COOKIE, binding, max_age=int(oauth_service.REQUEST_TTL.total_seconds()), path="/api/oauth",
        httponly=True, secure=server.urls.issuer.startswith("https://"), samesite="lax",
    )
    return response


@router.post("/token", include_in_schema=False)
async def token(request: Request, db: AsyncSession = Depends(get_db)):
    server = _server(request)
    form = await request.form()
    try:
        repeated = _repeated(form)
        if repeated:
            raise oauth_service.OAuthError("invalid_request", "Repeated parameters: " + ", ".join(repeated))
        client_id = _text(form, "client_id")
        if not client_id or not server.resolver.is_allowed(client_id):
            raise oauth_service.OAuthError("invalid_client", "Unknown client", status=401)
        grant_type = _text(form, "grant_type")
        if grant_type == "authorization_code":
            body = await oauth_service.exchange_code(
                db, code=_text(form, "code"), client_id=client_id, redirect_uri=_text(form, "redirect_uri"),
                code_verifier=_text(form, "code_verifier"), resource=_text(form, "resource"),
                access_ttl=server.access_ttl,
            )
        elif grant_type == "refresh_token":
            body = await oauth_service.refresh_tokens(
                db, refresh_token=_text(form, "refresh_token"), client_id=client_id, scope=_text(form, "scope"),
                resource=_text(form, "resource"), access_ttl=server.access_ttl,
            )
        else:
            raise oauth_service.OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token")
    except oauth_service.OAuthError as exc:
        return _oauth_error(exc)
    return JSONResponse(body, headers=NO_STORE)


@router.post("/revoke", include_in_schema=False)
async def revoke(request: Request, db: AsyncSession = Depends(get_db)):
    form = await request.form()
    token_value, client_id = _text(form, "token"), _text(form, "client_id")
    if not token_value:
        return _oauth_error(oauth_service.OAuthError("invalid_request", "token is required"))
    if client_id and _server(request).resolver.is_allowed(client_id):
        await oauth_service.revoke_token(db, token=token_value, client_id=client_id)
    return JSONResponse({}, headers=NO_STORE)


class ConsentDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approve: bool
    lifetime_days: Literal[7, 30, 90] = oauth_service.DEFAULT_LIFETIME_DAYS


class LifetimeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lifetime_days: Literal[7, 30, 90]


@router.get("/requests/{request_id}")
async def consent_request(
    request_id: str, request: Request,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    row = await oauth_service.pending_authorization(db, request_id, request.cookies.get(BINDING_COOKIE))
    if row is None:
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    return JSONResponse(oauth_service.describe_authorization(row, current_user), headers=NO_STORE)


@router.post("/requests/{request_id}/decision")
async def consent_decision(
    request_id: str, decision: ConsentDecision, request: Request,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "授权外部应用连接")
    location = await oauth_service.decide_authorization(
        db, request_id, binding=request.cookies.get(BINDING_COOKIE), user_id=current_user.id, approve=decision.approve,
        lifetime_days=decision.lifetime_days, issuer=_server(request).urls.issuer,
    )
    if location is None:
        raise HTTPException(status_code=404, detail=REQUEST_GONE)
    return JSONResponse({"redirect_to": location}, headers=NO_STORE)


@router.get("/grants")
async def connected_apps(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    return {"grants": await oauth_service.list_grants(db, current_user.id),
            "lifetime_days_options": list(oauth_service.LIFETIME_DAYS_OPTIONS)}


@router.patch("/grants/{grant_id}")
async def change_connection_lifetime(
    grant_id: int, update: LifetimeUpdate,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    ensure_not_locked_demo_account(current_user, "修改外部应用授权")
    view = await oauth_service.set_grant_lifetime(
        db, user_id=current_user.id, grant_id=grant_id, lifetime_days=update.lifetime_days,
    )
    if view is None:
        raise HTTPException(status_code=404, detail=GRANT_GONE)
    return view


@router.delete("/grants/{grant_id}")
async def disconnect(grant_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_not_locked_demo_account(current_user, "管理外部应用连接")
    if not await oauth_service.revoke_user_grant(db, user_id=current_user.id, grant_id=grant_id):
        raise HTTPException(status_code=404, detail=GRANT_GONE)
    return {"ok": True}
