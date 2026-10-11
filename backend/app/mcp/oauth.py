"""OAuth wiring for the MCP endpoint: public URLs, discovery documents, the 401 challenge, mounting.

OAuth is on when MCP is enabled and PUBLIC_BASE_URL names the origin clients reach Maieutor at.
"""
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

from app.mcp.oauth_clients import ClientResolver
from app.services.oauth_service import SUPPORTED_SCOPES

MCP_PATH = "/api/mcp"
DEFAULT_ALLOWED_CLIENTS = ("https://chatgpt.com/oauth/client.json", "https://chatgpt.com/oauth/*/client.json")
DEFAULT_ACCESS_TOKEN_MINUTES = 60


def parse_public_base_url(value: str) -> str:
    """The public origin, e.g. https://mnemox.example.com: https, no path (http only for localhost)."""
    parts = urlsplit(value.strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError("PUBLIC_BASE_URL must be an absolute https URL")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("PUBLIC_BASE_URL must use https (http is accepted only for localhost)")
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("PUBLIC_BASE_URL must be an origin without path, query, fragment or credentials")
    return f"{parts.scheme}://{parts.netloc.lower()}"


@dataclass(frozen=True)
class OAuthUrls:
    issuer: str

    @property
    def resource(self) -> str:
        return self.issuer + MCP_PATH

    @property
    def resource_metadata(self) -> str:
        return self.issuer + "/.well-known/oauth-protected-resource" + MCP_PATH

    @property
    def host(self) -> str:
        return urlsplit(self.issuer).netloc


def oauth_urls(config) -> OAuthUrls | None:
    base = getattr(config, "PUBLIC_BASE_URL", "") or ""
    if not getattr(config, "MCP_ENABLED", False) or not base.strip():
        return None
    return OAuthUrls(parse_public_base_url(base))


def challenge(urls: OAuthUrls, *, error: str | None = None, description: str | None = None) -> str:
    """RFC 6750 / RFC 9728 Bearer challenge pointing clients at the resource metadata."""
    parts = [f'resource_metadata="{urls.resource_metadata}"', f'scope="{" ".join(SUPPORTED_SCOPES)}"']
    if error:
        parts.append(f'error="{error}"')
    if description:
        parts.append(f'error_description="{description}"')
    return "Bearer " + ", ".join(parts)


def protected_resource_metadata(urls: OAuthUrls) -> dict:
    return {
        "resource": urls.resource,
        "authorization_servers": [urls.issuer],
        "scopes_supported": list(SUPPORTED_SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "Maieutor (启问)",
    }


def authorization_server_metadata(urls: OAuthUrls) -> dict:
    return {
        "issuer": urls.issuer,
        "authorization_endpoint": urls.issuer + "/api/oauth/authorize",
        "token_endpoint": urls.issuer + "/api/oauth/token",
        "revocation_endpoint": urls.issuer + "/api/oauth/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        # Public clients only for now: PKCE protects the code; signed client assertions come later.
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(SUPPORTED_SCOPES),
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }


@dataclass(frozen=True)
class OAuthServer:
    urls: OAuthUrls
    resolver: ClientResolver
    access_ttl: timedelta


def mount_oauth(app, config, *, resolver: ClientResolver | None = None) -> OAuthServer | None:
    urls = oauth_urls(config)
    if urls is None:
        return None
    from app.routers import oauth as oauth_routes

    server = OAuthServer(
        urls=urls,
        resolver=resolver or ClientResolver(getattr(config, "MCP_OAUTH_ALLOWED_CLIENTS", DEFAULT_ALLOWED_CLIENTS)),
        access_ttl=timedelta(minutes=getattr(config, "MCP_OAUTH_ACCESS_TOKEN_MINUTES", DEFAULT_ACCESS_TOKEN_MINUTES)),
    )
    app.state.oauth = server
    app.include_router(oauth_routes.well_known)
    app.include_router(oauth_routes.router, prefix="/api/oauth", tags=["MCP OAuth"])
    return server
