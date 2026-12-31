"""Small provider-agnostic web search helper used when the LLM provider has no hosted search tool."""
from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
import json
import re
from typing import Any, Iterable
from urllib.parse import parse_qs, unquote, urljoin, urlparse, urlsplit
import xml.etree.ElementTree as ET

import httpx

from app.services.search_quality import enhance_search_results
from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url

_MAX_TAVILY_RESPONSE_BYTES = 1_048_576
_MAX_PUBLIC_WEB_HTML_BYTES = 1_572_864
_MAX_PUBLIC_WEB_REDIRECTS = 3


async def _bounded_post_json(
    client: Any,
    url: str,
    *,
    payload: dict[str, Any],
    headers: dict[str, str],
    max_bytes: int = _MAX_TAVILY_RESPONSE_BYTES,
) -> dict[str, Any]:
    """POST JSON over a public web client with a strict response size cap."""
    validate_public_web_url(url)
    stream_fn = getattr(client, "stream", None)
    if callable(stream_fn):
        async with stream_fn("POST", url, json=payload, headers=headers) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                if len(body) + len(chunk) > max_bytes:
                    raise ValueError("Search API response exceeded maximum allowed size")
                body.extend(chunk)
            parsed = json.loads(body.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}

    response = await client.post(url, json=payload, headers=headers)
    response.raise_for_status()
    raw_content = getattr(response, "content", b"")
    if isinstance(raw_content, (bytes, bytearray)) and len(raw_content) > max_bytes:
        raise ValueError("Search API response exceeded maximum allowed size")
    parsed = response.json()
    return parsed if isinstance(parsed, dict) else {}


async def _bounded_public_get_text(
    client: Any,
    url: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    max_bytes: int = _MAX_PUBLIC_WEB_HTML_BYTES,
    max_redirects: int = _MAX_PUBLIC_WEB_REDIRECTS,
) -> str:
    """GET public HTML/RSS with per-hop SSRF redirect validation and byte cap."""
    current_url = validate_public_web_url(url)
    req_params = params
    stream_fn = getattr(client, "stream", None)

    for hop in range(max_redirects + 1):
        validate_public_web_url(current_url)
        if callable(stream_fn):
            async with stream_fn("GET", current_url, params=req_params, headers=headers) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    if hop >= max_redirects:
                        raise ValueError("Too many redirects during web search")
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("Invalid redirect during web search")
                    current_url = validate_public_web_url(urljoin(current_url, location))
                    req_params = None
                    continue
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    remaining = max_bytes - len(body)
                    if remaining <= 0:
                        break
                    body.extend(chunk[:remaining])
                    if len(body) >= max_bytes:
                        break
                encoding = response.encoding or "utf-8"
                try:
                    return body.decode(encoding, errors="replace")
                except LookupError:
                    return body.decode("utf-8", errors="replace")

        response = await client.get(current_url, params=req_params, headers=headers)
        if response.status_code in (301, 302, 303, 307, 308):
            if hop >= max_redirects:
                raise ValueError("Too many redirects during web search")
            location = response.headers.get("location")
            if not location:
                raise ValueError("Invalid redirect during web search")
            current_url = validate_public_web_url(urljoin(current_url, location))
            req_params = None
            continue
        response.raise_for_status()
        return (response.text or "")[:max_bytes]

    raise ValueError("Too many redirects during web search")


def citation_url(url: object) -> str:
    """Accept only complete web links that can be displayed as a single citation."""
    if not isinstance(url, str) or len(url) > 1500 or re.search(r'[\s\x00-\x1f<>\\]', url):
        return ''
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None:
            return url
    except ValueError:
        pass
    return ''


@dataclass
class WebSearchResult:
    title: str
    url: str
    snippet: str = ""
    source_provider: str = "local"
    score: float | None = None
    published_date: str | None = None
    canonical_url: str | None = None
    source_domain: str | None = None
    credibility_score: float | None = None
    rank_score: float | None = None
    merged_from_providers: list[str] = field(default_factory=list)


@dataclass
class SearchProviderSettings:
    enabled: bool = False
    provider: str = "auto"
    tavily_api_key: str = ""
    provider_api_keys: dict[str, list[str]] = field(default_factory=dict)
    tavily_search_depth: str = "advanced"
    tavily_max_results: int = 8
    tavily_chunks_per_source: int = 3
    tavily_include_answer: bool = False
    tavily_include_raw_content: bool = False
    timeout_seconds: float = 12.0
    fallback_enabled: bool = True


class _DuckDuckGoHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[WebSearchResult] = []
        self._current: dict[str, str] | None = None
        self._capture: str | None = None
        self._capture_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: value or "" for key, value in attrs}
        classes = set(attr.get("class", "").split())

        if tag == "a" and "result__a" in classes:
            self._finish_current()
            self._current = {"title": "", "url": _clean_result_url(attr.get("href", "")), "snippet": ""}
            self._capture = "title"
            self._capture_depth = 1
            return

        if self._current is not None and "result__snippet" in classes:
            self._capture = "snippet"
            self._capture_depth = 1
            return

        if self._capture:
            self._capture_depth += 1

    def handle_endtag(self, _tag: str) -> None:
        if not self._capture:
            return
        self._capture_depth -= 1
        if self._capture_depth <= 0:
            self._capture = None
            self._capture_depth = 0

    def handle_data(self, data: str) -> None:
        if self._current is None or not self._capture:
            return
        text = " ".join(data.split())
        if not text:
            return
        previous = self._current.get(self._capture, "")
        self._current[self._capture] = f"{previous} {text}".strip()

    def close(self) -> None:
        super().close()
        self._finish_current()

    def _finish_current(self) -> None:
        if not self._current:
            return
        title = self._current.get("title", "").strip()
        url = self._current.get("url", "").strip()
        snippet = self._current.get("snippet", "").strip()
        if title and url.startswith(("http://", "https://")):
            self.results.append(WebSearchResult(title=title, url=url, snippet=snippet, source_provider="duckduckgo"))
        self._current = None
        self._capture = None
        self._capture_depth = 0


def _clean_result_url(raw_url: str) -> str:
    if raw_url.startswith("//"):
        raw_url = f"https:{raw_url}"
    parsed = urlparse(raw_url)
    query = parse_qs(parsed.query)
    if "uddg" in query and query["uddg"]:
        return unquote(query["uddg"][0])
    return raw_url


def parse_duckduckgo_html(html: str, limit: int = 5) -> list[WebSearchResult]:
    parser = _DuckDuckGoHTMLParser()
    parser.feed(html)
    parser.close()
    return _dedupe_results(parser.results)[:limit]


class _BingHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[WebSearchResult] = []
        self._current: dict[str, str] | None = None
        self._li_depth = 0
        self._capture: str | None = None
        self._capture_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {key: value or "" for key, value in attrs}
        classes = set(attr.get("class", "").split())

        if tag == "li" and "b_algo" in classes:
            self._finish_current()
            self._current = {"title": "", "url": "", "snippet": ""}
            self._li_depth = 1
            return

        if self._current is None:
            return

        if tag == "li":
            self._li_depth += 1

        if tag == "a" and not self._current.get("url"):
            href = attr.get("href", "").strip()
            if href.startswith(("http://", "https://")):
                self._current["url"] = _clean_result_url(href)
                self._capture = "title"
                self._capture_depth = 1
                return

        if tag == "p":
            self._capture = "snippet"
            self._capture_depth = 1
            return

        if self._capture:
            self._capture_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self._current is not None and tag == "li":
            self._li_depth -= 1
            if self._li_depth <= 0:
                self._finish_current()
                return

        if not self._capture:
            return
        self._capture_depth -= 1
        if self._capture_depth <= 0:
            self._capture = None
            self._capture_depth = 0

    def handle_data(self, data: str) -> None:
        if self._current is None or not self._capture:
            return
        text = " ".join(data.split())
        if not text:
            return
        previous = self._current.get(self._capture, "")
        self._current[self._capture] = f"{previous} {text}".strip()

    def close(self) -> None:
        super().close()
        self._finish_current()

    def _finish_current(self) -> None:
        if not self._current:
            return
        title = self._current.get("title", "").strip()
        url = self._current.get("url", "").strip()
        snippet = self._current.get("snippet", "").strip()
        if title and url.startswith(("http://", "https://")):
            self.results.append(WebSearchResult(title=title, url=url, snippet=snippet, source_provider="bing"))
        self._current = None
        self._capture = None
        self._capture_depth = 0
        self._li_depth = 0


def parse_bing_html(html: str, limit: int = 5) -> list[WebSearchResult]:
    parser = _BingHTMLParser()
    parser.feed(html)
    parser.close()
    return _dedupe_results(parser.results)[:limit]


def parse_bing_rss(xml_text: str, limit: int = 5) -> list[WebSearchResult]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    results: list[WebSearchResult] = []
    for item in root.findall("./channel/item"):
        title = " ".join((item.findtext("title", default="") or "").split())
        url = (item.findtext("link", default="") or "").strip()
        snippet = " ".join((item.findtext("description", default="") or "").split())
        if title and url.startswith(("http://", "https://")):
            results.append(WebSearchResult(title=title, url=_clean_result_url(url), snippet=snippet, source_provider="bing"))
    return _dedupe_results(results)[:limit]


def _dedupe_results(results: Iterable[WebSearchResult]) -> list[WebSearchResult]:
    return enhance_search_results(results)


def _coerce_results(results: Iterable[WebSearchResult | dict]) -> list[WebSearchResult]:
    coerced: list[WebSearchResult] = []
    for item in results:
        if isinstance(item, WebSearchResult):
            coerced.append(item)
            continue
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        score = item.get("score")
        try:
            score_value = float(score) if score is not None else None
        except (TypeError, ValueError):
            score_value = None
        coerced.append(
            WebSearchResult(
                title=str(item.get("title") or url).strip(),
                url=url,
                snippet=str(item.get("snippet") or item.get("content") or "").strip(),
                source_provider=str(item.get("source_provider") or "local").strip() or "local",
                score=score_value,
                published_date=str(item.get("published_date") or "").strip() or None,
            )
        )
    return coerced


async def _search_keyless_single(
    provider_id: str,
    query: str,
    *,
    limit: int,
    timeout: float,
    api_key: str = "",
    api_keys: list[str] | None = None,
) -> list[WebSearchResult]:
    from app.services.web_search_providers import search_single_keyless_provider

    kwargs: dict = {"limit": limit, "timeout": timeout, "api_key": api_key}
    if api_keys:
        kwargs["api_keys"] = api_keys
    return _coerce_results(await search_single_keyless_provider(provider_id, query, **kwargs))


async def _search_keyless_pool(
    query: str,
    *,
    limit: int,
    timeout: float,
    session_key: str | None = None,
    preferred_provider: str | None = None,
    exclude: set[str] | None = None,
    tavily_api_key: str = "",
    provider_api_keys: dict[str, list[str]] | None = None,
    providers: tuple[str, ...] | list[str] | None = None,
) -> list[WebSearchResult]:
    from app.services.web_search_providers import search_keyless_pool

    kwargs: dict = {
        "limit": limit,
        "timeout": timeout,
        "session_key": session_key,
        "preferred_provider": preferred_provider,
        "exclude": exclude,
        "tavily_api_key": tavily_api_key,
        "providers": providers,
    }
    if provider_api_keys:
        kwargs["provider_api_keys"] = provider_api_keys
    return _coerce_results(await search_keyless_pool(query, **kwargs))


def _resolve_tavily_keys(settings: SearchProviderSettings) -> list[str]:
    from app.services.web_search_providers import split_api_keys

    from_map = split_api_keys((settings.provider_api_keys or {}).get("tavily"))
    if from_map:
        return from_map
    return split_api_keys(settings.tavily_api_key)


def _resolve_provider_keys_map(settings: SearchProviderSettings) -> dict[str, list[str]]:
    from app.services.web_search_providers import split_api_keys

    resolved: dict[str, list[str]] = {}
    for pid, raw_keys in (settings.provider_api_keys or {}).items():
        keys = split_api_keys(raw_keys)
        if keys:
            resolved[pid] = keys
    if "tavily" not in resolved:
        legacy_tavily = split_api_keys(settings.tavily_api_key)
        if legacy_tavily:
            resolved["tavily"] = legacy_tavily
    return resolved


def _tavily_key_cooldown_seconds(exc: Exception) -> float:
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        code = exc.response.status_code
        body_lower = (exc.response.text or "").lower()
        if code in (402, 432, 433) or any(m in body_lower for m in ("quota", "usage limit", "credit", "exceeded", "insufficient")):
            return 3600.0
        if code == 429:
            return 60.0
        if code in (401, 403):
            return 1800.0
    return 30.0


async def _search_tavily(query: str, *, settings: SearchProviderSettings, limit: int) -> list[WebSearchResult]:
    from app.services.web_search_providers import default_keyless_pool

    clean_query = " ".join((query or "").split())
    keys = _resolve_tavily_keys(settings)
    if not clean_query or not keys:
        return []

    active_keys = default_keyless_pool.ordered_active_keys("tavily", keys)
    if not active_keys:
        raise httpx.HTTPError("All configured Tavily API keys are currently cooling down")

    max_results = max(1, min(int(limit or settings.tavily_max_results or 5), 10))
    payload = {
        "query": clean_query,
        "search_depth": settings.tavily_search_depth if settings.tavily_search_depth in {"basic", "advanced"} else "advanced",
        "max_results": max_results,
        "chunks_per_source": max(1, min(int(settings.tavily_chunks_per_source or 3), 5)),
        "include_answer": bool(settings.tavily_include_answer),
        "include_raw_content": bool(settings.tavily_include_raw_content),
    }

    last_error: Exception | None = None
    data: dict | None = None
    async with create_public_web_client(timeout=settings.timeout_seconds or 12.0) as client:
        for key in active_keys:
            headers = {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            }
            try:
                data = await _bounded_post_json(
                    client,
                    "https://api.tavily.com/search",
                    payload=payload,
                    headers=headers,
                )
                break
            except Exception as exc:
                last_error = exc
                default_keyless_pool.mark_key_cooldown("tavily", key, _tavily_key_cooldown_seconds(exc))
                continue

    if data is None:
        if last_error is not None:
            raise last_error
        return []

    results: list[WebSearchResult] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        score = item.get("score")
        try:
            score_value = float(score) if score is not None else None
        except (TypeError, ValueError):
            score_value = None
        results.append(
            WebSearchResult(
                title=str(item.get("title") or url).strip(),
                url=url,
                snippet=str(item.get("content") or item.get("snippet") or "").strip(),
                source_provider="tavily",
                score=score_value,
                published_date=str(item.get("published_date") or "").strip() or None,
            )
        )
    return _dedupe_results(results)[:limit]


async def _search_local_public_web(query: str, *, limit: int = 5, timeout: float = 8.0) -> list[WebSearchResult]:
    """Search DuckDuckGo, then Bing RSS/HTML, without requiring a key."""
    clean_query = " ".join((query or "").split())
    if not clean_query:
        return []

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125 Safari/537.36"
        )
    }
    async with create_public_web_client(timeout=timeout) as client:
        try:
            html_text = await _bounded_public_get_text(
                client,
                "https://html.duckduckgo.com/html/",
                params={"q": clean_query},
                headers=headers,
            )
            results = parse_duckduckgo_html(html_text, limit=limit)
            if results:
                return results
        except (httpx.HTTPError, ValueError):
            pass

        rss_text = await _bounded_public_get_text(
            client,
            "https://www.bing.com/search",
            params={"q": clean_query, "format": "rss"},
            headers=headers,
        )
        results = parse_bing_rss(rss_text, limit=limit)
        if results:
            return results

        bing_html = await _bounded_public_get_text(
            client,
            "https://www.bing.com/search",
            params={"q": clean_query},
            headers=headers,
        )
        return parse_bing_html(bing_html, limit=limit)


async def search_web(
    query: str,
    *,
    limit: int = 5,
    timeout: float = 8.0,
    settings: SearchProviderSettings | dict | None = None,
    session_key: str | None = None,
) -> list[WebSearchResult]:
    """Search a selected provider or keyless pool, with public web as final fallback."""
    if isinstance(settings, dict):
        allowed = SearchProviderSettings.__dataclass_fields__
        settings = SearchProviderSettings(**{key: value for key, value in settings.items() if key in allowed})

    effective = settings or SearchProviderSettings(timeout_seconds=timeout, fallback_enabled=True)
    eff_timeout = effective.timeout_seconds or timeout
    fetch_limit = max(1, min(int(limit or 5), 10))
    provider = (effective.provider or "auto").strip().lower()

    if provider == "local_fallback":
        results = await _search_local_public_web(query, limit=limit, timeout=eff_timeout)
        return enhance_search_results(results, limit=limit)

    from app.services.web_search_providers import (
        KEYLESS_PROVIDER_IDS,
        STRUCTURED_KEYLESS_PROVIDER_IDS,
    )

    ddgs_already_tried = False
    pool_providers: tuple[str, ...] = KEYLESS_PROVIDER_IDS
    provider_keys_map = _resolve_provider_keys_map(effective)
    tavily_keys = provider_keys_map.get("tavily", [])

    if provider in {"exa", "firecrawl", "parallel", "tinyfish", "tavily", "ddgs"}:
        results = []
        try:
            if provider == "tavily" and tavily_keys:
                results = await _search_tavily(query, settings=effective, limit=limit)
            else:
                if provider == "ddgs":
                    ddgs_already_tried = True
                single_kwargs: dict = {"limit": fetch_limit, "timeout": eff_timeout}
                if provider_keys_map.get(provider):
                    single_kwargs["api_keys"] = provider_keys_map[provider]
                results = await _search_keyless_single(provider, query, **single_kwargs)
            results = _coerce_results(results)
        except Exception:
            if not effective.fallback_enabled:
                raise
        if results:
            return enhance_search_results(results, limit=limit)
        if not effective.fallback_enabled:
            return []
        exclude = {provider}
    else:
        provider = provider if provider in {"auto", "random"} else "auto"
        paid_tavily_tried = False
        if provider == "auto" and effective.enabled and tavily_keys:
            paid_tavily_tried = True
            try:
                results = _coerce_results(await _search_tavily(query, settings=effective, limit=limit))
                if results:
                    return enhance_search_results(results, limit=limit)
            except Exception:
                pass
        exclude = {"tavily"} if paid_tavily_tried else None
        pool_providers = STRUCTURED_KEYLESS_PROVIDER_IDS if provider == "auto" else KEYLESS_PROVIDER_IDS
        if provider == "random":
            ddgs_already_tried = True

    try:
        pool_kwargs: dict = {
            "limit": fetch_limit,
            "timeout": eff_timeout,
            "session_key": session_key,
            "exclude": exclude,
        }
        if provider_keys_map:
            pool_kwargs["provider_api_keys"] = provider_keys_map
        if pool_providers != KEYLESS_PROVIDER_IDS:
            pool_kwargs["providers"] = pool_providers
        results = _coerce_results(await _search_keyless_pool(query, **pool_kwargs))
    except Exception:
        if not effective.fallback_enabled:
            raise
        results = []
    if results:
        return enhance_search_results(results, limit=limit)

    if effective.fallback_enabled and not ddgs_already_tried and pool_providers != KEYLESS_PROVIDER_IDS:
        try:
            results = _coerce_results(await _search_keyless_single(
                "ddgs", query, limit=fetch_limit, timeout=eff_timeout,
            ))
        except Exception:
            results = []
        if results:
            return enhance_search_results(results, limit=limit)

    if effective.fallback_enabled:
        results = await _search_local_public_web(
            query,
            limit=limit,
            timeout=eff_timeout,
        )
        return enhance_search_results(results, limit=limit)

    return []
