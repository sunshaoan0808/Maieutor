"""Keyless web-search adapters and a session-sticky, rate-limit-aware pool.

Results deliberately stay as plain dictionaries so this module can be used by
``web_search`` without importing its result/settings dataclasses.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import math
import os
import random
import re
import time
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode

import httpx

from app.utils.outbound_transport import create_public_web_client


STRUCTURED_KEYLESS_PROVIDER_IDS: tuple[str, ...] = ("exa", "firecrawl", "parallel", "tinyfish", "tavily")
KEYLESS_PROVIDER_IDS: tuple[str, ...] = (*STRUCTURED_KEYLESS_PROVIDER_IDS, "ddgs")
EXTRACT_PROVIDER_IDS: tuple[str, ...] = ("parallel", "firecrawl", "exa", "tavily")
MAX_MCP_RESPONSE_BYTES = 262_144
MAX_EXTRACT_RESPONSE_BYTES = 524_288
USER_AGENT = "Maieutor/1.0"

_API_KEY_ENV = {
    "exa": "EXA_API_KEY",
    "firecrawl": "FIRECRAWL_API_KEY",
    "parallel": "PARALLEL_API_KEY",
    "tinyfish": "TINYFISH_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "ddgs": "",
}
_MCP_ENDPOINTS = {
    "exa": "https://mcp.exa.ai/mcp",
    "firecrawl": "https://mcp.firecrawl.dev/v2/mcp",
    "parallel": "https://search.parallel.ai/mcp",
    "tinyfish": "https://agent.tinyfish.ai/mcp",
}


class ProviderSearchError(RuntimeError):
    def __init__(
        self, provider: str, message: str, *, status_code: int | None = None,
        retry_after: float | None = None, daily_cap: bool = False, quota_exhausted: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retry_after = retry_after
        self.daily_cap = daily_cap
        self.quota_exhausted = quota_exhausted


_KEY_SPLIT_RE = re.compile(r"[\r\n,;，；]+")
_QUOTA_ERROR_MARKERS = (
    b"daily_cap",
    b"daily keyless",
    b"quota",
    b"usage limit",
    b"credit",
    b"insufficient",
    b"plan limit",
    b"exceeded your",
)


def split_api_keys(raw: str | Sequence[str] | None) -> list[str]:
    """Split a single key or multiline/comma-separated key pool into ordered unique keys."""
    if raw is None:
        return []
    tokens: list[str] = []
    if isinstance(raw, str):
        tokens = _KEY_SPLIT_RE.split(raw)
    elif isinstance(raw, Sequence):
        for item in raw:
            if isinstance(item, str):
                tokens.extend(_KEY_SPLIT_RE.split(item))
    result: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        cleaned = token.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _key_fingerprint(key: str) -> str:
    return sha256(key.encode("utf-8")).hexdigest()[:12]


def parse_retry_after(
    header_value: str | None, *, default_seconds: float = 60.0, daily_cap: bool = False,
) -> float:
    if daily_cap:
        return 1800.0
    seconds = default_seconds
    if header_value:
        try:
            seconds = float(header_value)
        except (ValueError, TypeError):
            try:
                retry_at = parsedate_to_datetime(header_value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                seconds = retry_at.timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = default_seconds
    if not math.isfinite(seconds):
        seconds = default_seconds
    return max(5.0, seconds)


def _rpc_result(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    if "result" in payload:
        if not isinstance(payload["result"], dict):
            raise ValueError("MCP result must be a JSON object")
        return payload["result"]
    if "error" in payload:
        raise ValueError("MCP JSON-RPC returned an error")
    return None


def unwrap_mcp_result(body_text: str) -> dict[str, Any]:
    """Unwrap a JSON-RPC response, including an SSE transport's data events."""
    try:
        payload = json.loads(body_text)
    except ValueError:
        payload = None
    result = _rpc_result(payload)
    if result is not None:
        return result

    for line in body_text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            payload = json.loads(line[5:].lstrip())
        except ValueError:
            # Ignore keepalives, [DONE], and unrelated/non-JSON SSE messages.
            continue
        result = _rpc_result(payload)
        if result is not None:
            return result
    raise ValueError("MCP response did not contain a JSON-RPC result")


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _normalise_result(
    provider: str, *, url: Any, title: Any = "", snippet: Any = "",
    score: Any = None, published_date: Any = None,
) -> dict[str, Any] | None:
    url = _text(url)
    if not url.startswith(("https://", "http://")):
        return None
    try:
        score = float(score) if score is not None else None
        if score is not None and not math.isfinite(score):
            score = None
    except (ValueError, TypeError, OverflowError):
        score = None
    published_date = _text(published_date)
    return {
        "title": " ".join(_text(title).split()) or url,
        "url": url,
        "snippet": _text(snippet),
        "source_provider": provider,
        "score": score,
        "published_date": (
            published_date if published_date and published_date.upper() != "N/A" else None
        ),
    }


def _json_object(text: str) -> dict[str, Any]:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("Search response must be a JSON object")
    return payload


def _result_rows(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("Search results must be a list")
    return [item for item in value if isinstance(item, dict)]


def parse_exa_text(text: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for block in text.replace("\r\n", "\n").split("\n\n---\n\n"):
        fields: dict[str, str] = {}
        snippets: dict[str, list[str]] = {}
        capture: str | None = None
        for raw_line in block.splitlines():
            line = raw_line.strip()
            name, separator, value = line.partition(":")
            if separator and name in ("URL", "Title", "Published"):
                fields[name] = value.strip()
                capture = None
            elif separator and name in ("Highlights", "Text"):
                capture = name
                snippets.setdefault(name, []).append(value.strip())
            elif capture:
                snippets[capture].append(raw_line.rstrip())
        highlights = "\n".join(snippets.get("Highlights", [])).strip()
        snippet = highlights or "\n".join(snippets.get("Text", [])).strip()
        item = _normalise_result(
            "exa", url=fields.get("URL"), title=fields.get("Title"),
            snippet=snippet[:1600], published_date=fields.get("Published"),
        )
        if item is not None:
            results.append(item)
    return results


def parse_firecrawl_payload(text: str) -> list[dict[str, Any]]:
    data = _json_object(text).get("data") or {}
    if not isinstance(data, dict):
        raise ValueError("Firecrawl data must be a JSON object")
    results: list[dict[str, Any]] = []
    for row in _result_rows(data.get("web")):
        item = _normalise_result(
            "firecrawl", url=row.get("url"), title=row.get("title"),
            snippet=row.get("description"),
        )
        if item is not None:
            results.append(item)
    return results


def parse_parallel_result(result_obj: dict[str, Any]) -> list[dict[str, Any]]:
    data = result_obj.get("structuredContent")
    if data is None:
        content = result_obj.get("content") or []
        if not isinstance(content, list) or not content or not isinstance(content[0], dict):
            return []
        text = content[0].get("text")
        if not isinstance(text, str):
            return []
        data = _json_object(text)
    if not isinstance(data, dict):
        raise ValueError("Parallel structured content must be a JSON object")
    results: list[dict[str, Any]] = []
    for row in _result_rows(data.get("results")):
        excerpts = row.get("excerpts") or []
        snippet = (
            "\n\n".join(part for part in excerpts if isinstance(part, str))
            if isinstance(excerpts, list) else _text(excerpts)
        )
        item = _normalise_result(
            "parallel", url=row.get("url"), title=row.get("title"),
            snippet=snippet, published_date=row.get("publish_date"),
        )
        if item is not None:
            results.append(item)
    return results


def parse_tinyfish_payload(text: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for row in _result_rows(_json_object(text).get("results")):
        item = _normalise_result(
            "tinyfish", url=row.get("url"), title=row.get("title"),
            snippet=row.get("snippet") or row.get("content"),
        )
        if item is not None:
            results.append(item)
    return results


def parse_tavily_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for row in _result_rows(data.get("results")):
        item = _normalise_result(
            "tavily", url=row.get("url"), title=row.get("title"),
            snippet=row.get("content") or row.get("snippet"),
            score=row.get("score"), published_date=row.get("published_date"),
        )
        if item is not None:
            results.append(item)
    return results


def parse_ddgs_results(rows: Any) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for row in _result_rows(rows):
        snippet = _text(row.get("body") or row.get("snippet") or row.get("content"))[:1600]
        item = _normalise_result(
            "ddgs",
            url=row.get("href") or row.get("url"),
            title=row.get("title"),
            snippet=snippet,
            published_date=row.get("date") or row.get("published_date"),
        )
        if item is not None:
            results.append(item)
    return results


def _valid_extract_url(candidate: Any, fallback_url: str) -> str:
    value = _text(candidate)
    if value.startswith(("https://", "http://")):
        return value
    return fallback_url


def parse_parallel_extract(result_obj: dict[str, Any], *, fallback_url: str) -> dict[str, Any] | None:
    if not isinstance(result_obj, dict):
        return None
    data = result_obj.get("structuredContent")
    if data is None:
        content = result_obj.get("content") or []
        if not isinstance(content, list) or not content or not isinstance(content[0], dict):
            return None
        text = content[0].get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        try:
            data = _json_object(text)
        except ValueError:
            return None
    if not isinstance(data, dict):
        return None
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        return None
    rows = [item for item in raw_results if isinstance(item, dict)]
    if not rows:
        return None
    row = rows[0]
    full_content = _text(row.get("full_content"))
    if full_content:
        markdown = full_content
    else:
        excerpts = row.get("excerpts") or []
        if isinstance(excerpts, list):
            markdown = "\n\n".join(
                part.strip() for part in excerpts if isinstance(part, str) and part.strip()
            ).strip()
        else:
            markdown = _text(excerpts)
    if not markdown:
        return None
    return {
        "url": _valid_extract_url(row.get("url"), fallback_url),
        "title": " ".join(_text(row.get("title")).split()),
        "markdown": markdown,
        "extractor": "parallel",
    }


def parse_firecrawl_scrape(text: str, *, fallback_url: str) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    nested = data.get("data") if isinstance(data.get("data"), dict) else {}
    markdown = _text(data.get("markdown")) or _text(nested.get("markdown"))
    if not markdown:
        return None
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else None
    if meta is None and isinstance(nested.get("metadata"), dict):
        meta = nested.get("metadata")
    meta = meta or {}
    title = " ".join(_text(meta.get("title") or data.get("title") or nested.get("title")).split())
    url = _valid_extract_url(
        meta.get("sourceURL") or meta.get("url") or data.get("url") or nested.get("url"),
        fallback_url,
    )
    return {
        "url": url,
        "title": title,
        "markdown": markdown,
        "extractor": "firecrawl",
    }


def parse_exa_fetch(text: str, *, fallback_url: str) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.replace("\r\n", "\n").splitlines()
    title = ""
    start = 0
    while start < len(lines) and not lines[start].strip():
        start += 1
    if start >= len(lines):
        return None

    kept = list(lines[start:])
    first_stripped = kept[0].strip()
    if first_stripped.startswith("# "):
        title = " ".join(first_stripped[2:].split())
        # Strip a leading URL: header line immediately after the title heading.
        probe = 1
        while probe < len(kept) and not kept[probe].strip():
            probe += 1
        if probe < len(kept) and kept[probe].strip().lower().startswith("url:"):
            del kept[probe]
    elif first_stripped.lower().startswith("url:"):
        del kept[0]
        while kept and not kept[0].strip():
            del kept[0]
        if kept and kept[0].strip().startswith("# "):
            title = " ".join(kept[0].strip()[2:].split())

    markdown = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if not markdown:
        return None
    return {
        "url": fallback_url,
        "title": title,
        "markdown": markdown,
        "extractor": "exa",
    }


def parse_tavily_extract(data: dict[str, Any], *, fallback_url: str) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    raw_results = data.get("results")
    if not isinstance(raw_results, list):
        return None
    rows = [item for item in raw_results if isinstance(item, dict)]
    if not rows:
        return None
    row = rows[0]
    markdown = _text(row.get("raw_content")) or _text(row.get("content"))
    if not markdown:
        return None
    return {
        "url": _valid_extract_url(row.get("url"), fallback_url),
        "title": " ".join(_text(row.get("title")).split()),
        "markdown": markdown,
        "extractor": "tavily",
    }


def _response_error(
    provider: str, response: httpx.Response, body: bytes | bytearray, *,
    oversized: bool = False, max_bytes: int = MAX_MCP_RESPONSE_BYTES,
) -> ProviderSearchError:
    body_lower = body.lower()
    daily_cap = b"daily_cap" in body_lower or b"daily keyless" in body_lower
    quota_exhausted = (
        daily_cap
        or response.status_code in (402, 432, 433)
        or any(marker in body_lower for marker in _QUOTA_ERROR_MARKERS)
    )
    return ProviderSearchError(
        provider,
        (
            f"{provider} response exceeded {max_bytes} byte size limit"
            if oversized else f"{provider} search returned HTTP {response.status_code}"
        ),
        status_code=response.status_code if response.status_code >= 400 else None,
        retry_after=parse_retry_after(
            response.headers.get("Retry-After"), daily_cap=(daily_cap or quota_exhausted),
        ),
        daily_cap=daily_cap,
        quota_exhausted=quota_exhausted,
    )


async def _post_stream(
    client: httpx.AsyncClient, provider: str, url: str, *,
    headers: dict[str, str], payload: dict[str, Any],
    max_bytes: int = MAX_MCP_RESPONSE_BYTES,
) -> tuple[str, httpx.Headers]:
    async with client.stream("POST", url, headers=headers, json=payload) as response:
        body = bytearray()
        async for chunk in response.aiter_bytes():
            remaining = max_bytes - len(body)
            if len(chunk) > remaining:
                # Never decode or accumulate a response larger than the cap,
                # including decompressed streams and HTTP error responses.
                body.extend(chunk[:remaining])
                raise _response_error(provider, response, body, oversized=True, max_bytes=max_bytes)
            body.extend(chunk)
        if response.status_code >= 400:
            raise _response_error(provider, response, body, max_bytes=max_bytes)
        return body.decode("utf-8"), response.headers


def _mcp_text(result: dict[str, Any], *, separator: str = "\n") -> str:
    content = result.get("content") or []
    if not isinstance(content, list):
        raise ValueError("MCP content must be a list")
    return separator.join(
        item["text"] for item in content
        if isinstance(item, dict) and isinstance(item.get("text"), str)
    )


async def _search_mcp(
    provider: str, query: str, *, limit: int, timeout: float, api_key: str,
) -> list[dict[str, Any]]:
    url = _MCP_ENDPOINTS[provider]
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    count = max(1, min(limit, 10))
    if provider == "exa":
        if api_key:
            url += "?" + urlencode({"exaApiKey": api_key})
        tool, arguments = "web_search_exa", {"query": query, "numResults": count}
    elif provider == "firecrawl":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        tool, arguments = "firecrawl_search", {"query": query, "limit": count}
    elif provider == "parallel":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        tool, arguments = "web_search", {"objective": query, "search_queries": [query]}
    else:
        if api_key:
            headers["X-API-Key"] = api_key
        else:
            headers["X-TinyFish-Access-Mode"] = "keyless"
        tool, arguments = "search", {"query": query}

    async with create_public_web_client(timeout=timeout) as client:
        call_id = 1
        if provider == "tinyfish" and api_key:
            init_text, init_headers = await _post_stream(
                client, provider, url, headers=headers,
                payload={
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "maieutor", "version": "1.0"},
                    },
                },
            )
            unwrap_mcp_result(init_text)
            session_id = init_headers.get("mcp-session-id")
            if not session_id:
                raise ProviderSearchError(provider, "TinyFish initialize omitted mcp-session-id")
            headers["Mcp-Session-Id"] = session_id
            await _post_stream(
                client, provider, url, headers=headers,
                payload={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            call_id = 2
        body, _ = await _post_stream(
            client, provider, url, headers=headers,
            payload={
                "jsonrpc": "2.0", "id": call_id, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
        )
    result = unwrap_mcp_result(body)
    if result.get("isError"):
        raise ProviderSearchError(provider, f"{provider} MCP search tool returned an error")
    if provider == "exa":
        return parse_exa_text(_mcp_text(result, separator="\n\n---\n\n"))
    if provider == "firecrawl":
        return parse_firecrawl_payload(_mcp_text(result))
    if provider == "parallel":
        return parse_parallel_result(result)
    return parse_tinyfish_payload(_mcp_text(result))


async def _search_tavily(
    query: str, *, limit: int, timeout: float, api_key: str,
) -> list[dict[str, Any]]:
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    async with create_public_web_client(timeout=timeout) as client:
        body, _ = await _post_stream(
            client, "tavily", "https://api.tavily.com/search", headers=headers,
            payload={
                "query": query, "search_depth": "basic", "chunks_per_source": 3,
                "max_results": max(1, min(limit, 10)),
            },
        )
    return parse_tavily_response(_json_object(body))


async def _extract_mcp(
    provider: str, url: str, *, timeout: float, api_key: str,
) -> dict[str, Any] | None:
    endpoint = _MCP_ENDPOINTS[provider]
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if provider == "parallel":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        tool, arguments = "web_fetch", {"urls": [url]}
    elif provider == "firecrawl":
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        tool, arguments = "firecrawl_scrape", {"url": url, "formats": ["markdown"]}
    elif provider == "exa":
        if api_key:
            endpoint += "?" + urlencode({"exaApiKey": api_key})
        tool, arguments = "web_fetch_exa", {"urls": [url]}
    else:
        raise ValueError(f"Unsupported MCP extract provider: {provider}")

    async with create_public_web_client(timeout=timeout) as client:
        body, _ = await _post_stream(
            client, provider, endpoint, headers=headers,
            payload={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            },
            max_bytes=MAX_EXTRACT_RESPONSE_BYTES,
        )
    result = unwrap_mcp_result(body)
    if result.get("isError"):
        raise ProviderSearchError(provider, f"{provider} MCP extract tool returned an error")
    if provider == "parallel":
        return parse_parallel_extract(result, fallback_url=url)
    if provider == "firecrawl":
        return parse_firecrawl_scrape(_mcp_text(result), fallback_url=url)
    return parse_exa_fetch(_mcp_text(result), fallback_url=url)


async def _extract_tavily(
    url: str, *, timeout: float, api_key: str,
) -> dict[str, Any] | None:
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    async with create_public_web_client(timeout=timeout) as client:
        body, _ = await _post_stream(
            client, "tavily", "https://api.tavily.com/extract", headers=headers,
            payload={"urls": [url]},
            max_bytes=MAX_EXTRACT_RESPONSE_BYTES,
        )
    return parse_tavily_extract(_json_object(body), fallback_url=url)


def _search_ddgs_sync(query: str, *, limit: int, timeout: float) -> list[dict[str, Any]]:
    try:
        from ddgs import DDGS
    except ImportError as exc:
        raise ProviderSearchError("ddgs", "ddgs package is not installed") from exc

    count = max(1, min(limit, 10))
    req_timeout = max(2, min(int(timeout or 10), 15))
    last_exc: Exception | None = None
    for backend in ("auto", "google,bing,yahoo,duckduckgo"):
        try:
            rows = DDGS(timeout=req_timeout).text(query, max_results=count, backend=backend)
            parsed = parse_ddgs_results(rows)
            if parsed:
                return parsed
        except Exception as exc:
            last_exc = exc
            continue
    if last_exc is not None:
        msg = str(last_exc)
        is_rate_limit = "429" in msg or "ratelimit" in msg.lower() or "rate limit" in msg.lower()
        raise ProviderSearchError(
            "ddgs",
            f"ddgs search failed: {msg}",
            status_code=429 if is_rate_limit else None,
            retry_after=60.0 if is_rate_limit else None,
        ) from last_exc
    return []


async def _search_ddgs(query: str, *, limit: int, timeout: float) -> list[dict[str, Any]]:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_search_ddgs_sync, query, limit=limit, timeout=timeout),
            timeout=max(2.0, float(timeout or 12.0)),
        )
    except asyncio.TimeoutError as exc:
        raise ProviderSearchError("ddgs", "ddgs search timed out") from exc


class KeylessSearchPool:
    def __init__(self) -> None:
        self._cooldown_until: dict[str, float] = {}
        self._key_cooldown_until: dict[tuple[str, str], float] = {}
        self._session_provider: OrderedDict[str, str] = OrderedDict()

    def reset_state(self) -> None:
        self._cooldown_until.clear()
        self._key_cooldown_until.clear()
        self._session_provider.clear()

    def is_cooling_down(self, provider_id: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        until = self._cooldown_until.get(provider_id)
        if until is not None and until > now:
            return True
        self._cooldown_until.pop(provider_id, None)
        return False

    def mark_cooldown(
        self, provider_id: str, seconds: float, now: float | None = None,
    ) -> None:
        now = time.monotonic() if now is None else now
        self._cooldown_until[provider_id] = max(
            self._cooldown_until.get(provider_id, 0.0), now + max(0.0, seconds),
        )

    def is_key_cooling_down(self, provider_id: str, key: str, now: float | None = None) -> bool:
        if not key:
            return False
        now = time.monotonic() if now is None else now
        token = (provider_id, _key_fingerprint(key))
        until = self._key_cooldown_until.get(token)
        if until is not None and until > now:
            return True
        self._key_cooldown_until.pop(token, None)
        return False

    def mark_key_cooldown(
        self, provider_id: str, key: str, seconds: float, now: float | None = None,
    ) -> None:
        if not key:
            return
        now = time.monotonic() if now is None else now
        token = (provider_id, _key_fingerprint(key))
        self._key_cooldown_until[token] = max(
            self._key_cooldown_until.get(token, 0.0), now + max(0.0, seconds),
        )

    def _cooldown_seconds_for_key_error(self, exc: ProviderSearchError) -> float:
        if exc.quota_exhausted or exc.daily_cap or exc.status_code in (402, 432, 433):
            return 3600.0
        if exc.status_code == 429:
            return exc.retry_after or 60.0
        if exc.status_code in (401, 403):
            return 1800.0
        return 30.0

    def resolve_provider_keys(
        self,
        provider_id: str,
        *,
        api_key: str = "",
        api_keys: Sequence[str] | None = None,
    ) -> list[str]:
        if provider_id == "ddgs":
            return []
        keys = split_api_keys(api_keys) if api_keys is not None else []
        if api_key:
            for k in split_api_keys(api_key):
                if k not in keys:
                    keys.append(k)
        if keys:
            return keys
        env_name = _API_KEY_ENV.get(provider_id, "")
        return split_api_keys(os.getenv(env_name)) if env_name else []

    def ordered_active_keys(
        self,
        provider_id: str,
        keys: Sequence[str],
        *,
        now: float | None = None,
    ) -> list[str]:
        """Return configured keys that are not currently in cooldown, preserving priority order."""
        now = time.monotonic() if now is None else now
        return [key for key in keys if key and not self.is_key_cooling_down(provider_id, key, now=now)]

    async def search_provider(
        self, provider_id: str, query: str, *, limit: int = 8,
        timeout: float = 12.0, api_key: str = "", api_keys: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        if provider_id not in KEYLESS_PROVIDER_IDS:
            raise ValueError(f"Unknown keyless search provider: {provider_id}")
        if provider_id == "ddgs":
            results = await _search_ddgs(query, limit=limit, timeout=timeout)
            return results[:max(0, limit)]

        keys = self.resolve_provider_keys(provider_id, api_key=api_key, api_keys=api_keys)
        if not keys:
            if provider_id == "tavily":
                results = await _search_tavily(query, limit=limit, timeout=timeout, api_key="")
            else:
                results = await _search_mcp(
                    provider_id, query, limit=limit, timeout=timeout, api_key="",
                )
            return results[:max(0, limit)]

        active_keys = self.ordered_active_keys(provider_id, keys)
        if not active_keys:
            raise ProviderSearchError(
                provider_id,
                f"All configured {provider_id} API keys are currently cooling down",
                status_code=429,
                retry_after=60.0,
                quota_exhausted=True,
            )

        last_exc: Exception | None = None
        for key in active_keys:
            try:
                if provider_id == "tavily":
                    results = await _search_tavily(query, limit=limit, timeout=timeout, api_key=key)
                else:
                    results = await _search_mcp(
                        provider_id, query, limit=limit, timeout=timeout, api_key=key,
                    )
                return results[:max(0, limit)]
            except ProviderSearchError as exc:
                last_exc = exc
                self.mark_key_cooldown(provider_id, key, self._cooldown_seconds_for_key_error(exc))
                continue
            except (httpx.TimeoutException, httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                self.mark_key_cooldown(provider_id, key, 30.0)
                continue
        if last_exc is not None:
            raise last_exc
        return []

    def _cooldown_for_error(self, provider: str, exc: ProviderSearchError) -> None:
        if exc.status_code in (402, 432, 433) or exc.quota_exhausted:
            self.mark_cooldown(provider, 1800.0)
        elif exc.status_code == 429:
            self.mark_cooldown(
                provider, 1800.0 if exc.daily_cap else (exc.retry_after or 60.0),
            )
        elif exc.status_code in (401, 403):
            self.mark_cooldown(provider, 600.0)
        elif exc.status_code is None or exc.status_code >= 500:
            self.mark_cooldown(provider, 30.0)

    async def extract_provider(
        self, provider_id: str, url: str, *, timeout: float = 15.0,
        api_key: str = "", api_keys: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        if provider_id not in EXTRACT_PROVIDER_IDS:
            raise ValueError(f"Unknown keyless extract provider: {provider_id}")
        keys = self.resolve_provider_keys(provider_id, api_key=api_key, api_keys=api_keys)
        if not keys:
            if provider_id == "tavily":
                return await _extract_tavily(url, timeout=timeout, api_key="")
            return await _extract_mcp(provider_id, url, timeout=timeout, api_key="")

        active_keys = self.ordered_active_keys(provider_id, keys)
        if not active_keys:
            raise ProviderSearchError(
                provider_id,
                f"All configured {provider_id} API keys are currently cooling down",
                status_code=429,
                retry_after=60.0,
                quota_exhausted=True,
            )

        last_exc: Exception | None = None
        for key in active_keys:
            try:
                if provider_id == "tavily":
                    return await _extract_tavily(url, timeout=timeout, api_key=key)
                return await _extract_mcp(provider_id, url, timeout=timeout, api_key=key)
            except ProviderSearchError as exc:
                last_exc = exc
                self.mark_key_cooldown(provider_id, key, self._cooldown_seconds_for_key_error(exc))
                continue
            except (httpx.TimeoutException, httpx.HTTPError, ValueError) as exc:
                last_exc = exc
                self.mark_key_cooldown(provider_id, key, 30.0)
                continue
        if last_exc is not None:
            raise last_exc
        return None

    async def extract_url(
        self, url: str, *, timeout: float = 15.0, tavily_api_key: str = "",
        provider_api_keys: Mapping[str, Sequence[str]] | None = None,
        providers: Sequence[str] | None = None,
    ) -> dict[str, Any] | None:
        pool_ids = tuple(
            pid for pid in (providers if providers is not None else EXTRACT_PROVIDER_IDS)
            if pid in EXTRACT_PROVIDER_IDS
        )
        now = time.monotonic()
        for provider in pool_ids:
            if self.is_cooling_down(provider, now=now):
                continue
            p_keys = provider_api_keys.get(provider) if provider_api_keys else None
            try:
                extracted = await self.extract_provider(
                    provider, url, timeout=timeout,
                    api_key=tavily_api_key if provider == "tavily" else "",
                    api_keys=p_keys,
                )
            except ProviderSearchError as exc:
                self._cooldown_for_error(provider, exc)
                continue
            except (httpx.TimeoutException, httpx.HTTPError, ValueError):
                self.mark_cooldown(provider, 30.0)
                continue
            except Exception:
                continue
            if (
                isinstance(extracted, dict)
                and isinstance(extracted.get("markdown"), str)
                and len(extracted["markdown"].strip()) >= 40
            ):
                return extracted
        return None

    async def search_pool(
        self, query: str, *, limit: int = 8, timeout: float = 12.0,
        session_key: str | None = None, preferred_provider: str | None = None,
        exclude: set[str] | None = None, tavily_api_key: str = "",
        provider_api_keys: Mapping[str, Sequence[str]] | None = None,
        providers: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        pool_ids = tuple(
            pid for pid in (providers if providers is not None else KEYLESS_PROVIDER_IDS)
            if pid in KEYLESS_PROVIDER_IDS
        )
        excluded = exclude or set()
        now = time.monotonic()

        def eligible(provider: str | None) -> bool:
            return (
                provider in pool_ids
                and provider not in excluded
                and not self.is_cooling_down(provider, now=now)
            )

        candidates: list[str] = []
        sticky = self._session_provider.get(session_key) if session_key is not None else None
        for provider in (preferred_provider, sticky):
            if eligible(provider) and provider not in candidates:
                candidates.append(provider)
        remaining = [
            provider for provider in pool_ids
            if eligible(provider) and provider not in candidates
        ]
        random.shuffle(remaining)
        candidates.extend(remaining)

        last_error: Exception | None = None
        empty_success = False
        for provider in candidates:
            p_keys = provider_api_keys.get(provider) if provider_api_keys else None
            call_kwargs: dict[str, Any] = {
                "limit": limit,
                "timeout": timeout,
                "api_key": tavily_api_key if provider == "tavily" else "",
            }
            if p_keys:
                call_kwargs["api_keys"] = p_keys
            try:
                results = await self.search_provider(provider, query, **call_kwargs)
            except ProviderSearchError as exc:
                last_error = exc
                self._cooldown_for_error(provider, exc)
                continue
            except (httpx.TimeoutException, httpx.HTTPError, ValueError) as exc:
                last_error = exc
                self.mark_cooldown(provider, 30.0)
                continue
            if not results:
                empty_success = True
                continue
            if session_key is not None:
                self._session_provider[session_key] = provider
                self._session_provider.move_to_end(session_key)
                while len(self._session_provider) > 512:
                    self._session_provider.popitem(last=False)
            return results[:limit]
        if last_error is not None and not empty_success:
            raise last_error
        return []


default_keyless_pool = KeylessSearchPool()


async def search_single_keyless_provider(
    provider_id: str, query: str, *, limit: int = 8,
    timeout: float = 12.0, api_key: str = "", api_keys: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {"limit": limit, "timeout": timeout, "api_key": api_key}
    if api_keys is not None:
        kwargs["api_keys"] = api_keys
    return await default_keyless_pool.search_provider(provider_id, query, **kwargs)


async def search_keyless_pool(
    query: str, *, limit: int = 8, timeout: float = 12.0,
    session_key: str | None = None, preferred_provider: str | None = None,
    exclude: set[str] | None = None, tavily_api_key: str = "",
    provider_api_keys: Mapping[str, Sequence[str]] | None = None,
    providers: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    kwargs: dict[str, Any] = {
        "limit": limit,
        "timeout": timeout,
        "session_key": session_key,
        "preferred_provider": preferred_provider,
        "exclude": exclude,
        "tavily_api_key": tavily_api_key,
        "providers": providers,
    }
    if provider_api_keys is not None:
        kwargs["provider_api_keys"] = provider_api_keys
    return await default_keyless_pool.search_pool(query, **kwargs)


async def extract_public_url_keyless(
    url: str, *, timeout: float = 15.0, tavily_api_key: str = "",
    provider_api_keys: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any] | None:
    return await default_keyless_pool.extract_url(
        url, timeout=timeout, tavily_api_key=tavily_api_key,
        provider_api_keys=provider_api_keys,
    )
