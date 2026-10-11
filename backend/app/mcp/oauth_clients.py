"""Which MCP clients may connect, and what their Client ID Metadata Documents (CIMD) say.

A CIMD client id is an HTTPS URL serving the client's metadata. Only allowlisted URLs are ever
fetched, so a client id can never make the server request an arbitrary address.
"""
import json
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

MAX_DOCUMENT_BYTES = 16 * 1024
FETCH_TIMEOUT_SECONDS = 5.0
MIN_TTL_SECONDS, DEFAULT_TTL_SECONDS, MAX_TTL_SECONDS = 300, 3600, 86400
# A cached document still serves while the client's host is unreachable, but never a rejected one.
STALE_GRACE_SECONDS = 7 * 86400
MAX_CLIENT_ID_LENGTH = 500
_WILDCARD_SEGMENT = "[A-Za-z0-9_-]{1,128}"


class ClientRejected(Exception):
    """This client may not connect."""


class ClientUnavailable(Exception):
    """The client's metadata could not be fetched right now."""


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    client_name: str
    redirect_uris: tuple[str, ...]

    @property
    def host(self) -> str:
        return urlsplit(self.client_id).hostname or ""


def _is_https_url(value) -> bool:
    if not isinstance(value, str) or not value or len(value) > 1000:
        return False
    parts = urlsplit(value)
    return (parts.scheme == "https" and bool(parts.hostname) and not parts.fragment
            and parts.username is None and parts.password is None)


def compile_allowlist(entries) -> list[re.Pattern]:
    """Allowlist entries are exact HTTPS URLs; `*` stands for exactly one path segment."""
    patterns = []
    for entry in entries:
        parts = urlsplit(entry) if isinstance(entry, str) else None
        if (parts is None or not _is_https_url(entry) or parts.query or "*" in parts.netloc
                or re.search(r"(?<!/)\*|\*(?!/|$)", parts.path)):
            raise ValueError(f"OAuth client allowlist entries must be https URLs; '*' only as a whole path segment: {entry!r}")
        patterns.append(re.compile(_WILDCARD_SEGMENT.join(re.escape(piece) for piece in entry.split("*"))))
    return patterns


def _cache_ttl(cache_control: str | None) -> int:
    header = (cache_control or "").lower()
    if "no-store" in header or "no-cache" in header:
        return MIN_TTL_SECONDS
    match = re.search(r"max-age=(\d+)", header)
    ttl = int(match.group(1)) if match else DEFAULT_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, ttl))


def parse_client_document(client_id: str, body: bytes) -> OAuthClient:
    try:
        document = json.loads(body)
    except ValueError as exc:
        raise ClientRejected("Client metadata is not valid JSON") from exc
    if not isinstance(document, dict):
        raise ClientRejected("Client metadata must be a JSON object")
    if document.get("client_id") != client_id:
        raise ClientRejected("Client metadata does not name this client_id")
    redirect_uris = document.get("redirect_uris")
    if (not isinstance(redirect_uris, list) or not 1 <= len(redirect_uris) <= 10
            or not all(_is_https_url(uri) for uri in redirect_uris)):
        raise ClientRejected("Client metadata must list 1-10 https redirect_uris")
    name = document.get("client_name")
    name = "".join(ch for ch in name if ch.isprintable()).strip()[:100] if isinstance(name, str) else ""
    return OAuthClient(client_id=client_id, client_name=name or urlsplit(client_id).hostname,
                       redirect_uris=tuple(redirect_uris))


class ClientResolver:
    def __init__(self, allowlist, *, transport: httpx.AsyncBaseTransport | None = None, clock=time.monotonic):
        self._patterns = compile_allowlist(allowlist)
        self._transport = transport
        self._clock = clock
        self._cache: dict[str, tuple[OAuthClient, float, float]] = {}

    def is_allowed(self, client_id) -> bool:
        return (isinstance(client_id, str) and len(client_id) <= MAX_CLIENT_ID_LENGTH
                and any(pattern.fullmatch(client_id) for pattern in self._patterns))

    async def resolve(self, client_id: str) -> OAuthClient:
        if not self.is_allowed(client_id):
            raise ClientRejected("This client is not allowed to connect")
        now = self._clock()
        cached = self._cache.get(client_id)
        if cached and now < cached[1]:
            return cached[0]
        try:
            client, ttl = await self._fetch(client_id)
        except ClientUnavailable:
            if cached and now < cached[2]:
                return cached[0]
            raise
        self._cache[client_id] = (client, now + ttl, now + ttl + STALE_GRACE_SECONDS)
        return client

    async def _fetch(self, client_id: str) -> tuple[OAuthClient, int]:
        body = bytearray()
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=FETCH_TIMEOUT_SECONDS,
                                         follow_redirects=False) as http:
                async with http.stream("GET", client_id, headers={"Accept": "application/json"}) as response:
                    if response.status_code != 200:
                        raise ClientUnavailable(f"Client metadata request returned HTTP {response.status_code}")
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_DOCUMENT_BYTES:
                            raise ClientRejected("Client metadata is too large")
                    ttl = _cache_ttl(response.headers.get("cache-control"))
        except httpx.HTTPError as exc:
            raise ClientUnavailable(f"Client metadata could not be fetched ({type(exc).__name__})") from exc
        return parse_client_document(client_id, bytes(body)), ttl
