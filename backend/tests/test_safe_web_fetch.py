"""Tests for safe_web_fetch keyless extract cascade, SSRF invariants, parsers, and runtime summaries."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.ai.codecs import ChatCompletionsCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import _digest_result, run_turn
from app.services import safe_web_fetch, web_search_providers as providers
from app.services.tool_registry import COACH_READ_TOOLS


@pytest.fixture(autouse=True)
def reset_extract_pool(monkeypatch):
    providers.default_keyless_pool.reset_state()
    for name in (
        "EXA_API_KEY", "FIRECRAWL_API_KEY", "PARALLEL_API_KEY",
        "TINYFISH_API_KEY", "TAVILY_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(providers.time, "monotonic", lambda: 100.0)
    yield
    providers.default_keyless_pool.reset_state()


def _install_direct_client(monkeypatch, handler):
    requests = []

    def dispatch(request):
        requests.append(request)
        return handler(request)

    def factory(*, timeout=20.0):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(dispatch),
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        )

    monkeypatch.setattr(safe_web_fetch, "create_public_web_client", factory)
    return requests


def _install_provider_client(monkeypatch, handler):
    requests = []

    def dispatch(request):
        requests.append(request)
        return handler(request)

    def factory(*, timeout=15.0):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(dispatch),
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        )

    monkeypatch.setattr(providers, "create_public_web_client", factory)
    return requests


def _mcp_json(result: dict, *, sse: bool = False) -> httpx.Response:
    envelope = {"jsonrpc": "2.0", "id": 1, "result": result}
    if sse:
        return httpx.Response(
            200,
            text=f"event: message\ndata: {json.dumps(envelope)}\n\n",
            headers={"content-type": "text/event-stream"},
        )
    return httpx.Response(200, json=envelope)


# ---------------------------------------------------------------------------
# 1. SSRF security invariants
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("bad_url", [
    "http://127.0.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "ftp://example.com/file.txt",
    "http://localhost/admin",
    "http://10.0.0.5/internal",
])
async def test_ssrf_urls_raise_value_error_and_never_call_keyless_extractors(monkeypatch, bad_url):
    fallback = AsyncMock(side_effect=AssertionError("keyless extractor must never run for SSRF URL"))
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    def forbid_client(*, timeout=20.0):
        raise AssertionError("direct HTTP client must never open for SSRF URL")

    monkeypatch.setattr(safe_web_fetch, "create_public_web_client", forbid_client)

    with pytest.raises(ValueError):
        await safe_web_fetch.fetch_public_url_text(bad_url)
    with pytest.raises(ValueError):
        await safe_web_fetch.fetch_public_url_markdown(bad_url)

    fallback.assert_not_awaited()


@pytest.mark.asyncio
async def test_redirect_to_private_ip_raises_value_error_without_calling_extractor(monkeypatch):
    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(302, headers={"location": "http://127.0.0.1/secret"}),
    )
    fallback = AsyncMock(side_effect=AssertionError("keyless extractor must never run on private redirect"))
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    with pytest.raises(ValueError):
        await safe_web_fetch.fetch_public_url_text("https://example.com/start")
    with pytest.raises(ValueError):
        await safe_web_fetch.fetch_public_url_markdown("https://example.com/start")

    fallback.assert_not_awaited()


# ---------------------------------------------------------------------------
# 2. Direct HTML fast path & binary rejection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_direct_html_fast_path_skips_keyless_extractors(monkeypatch):
    html = (
        "<html><head><title>FastAPI Tutorial</title></head>"
        "<body><article><h1>FastAPI Tutorial</h1>"
        "<p>FastAPI is a modern, fast web framework for building APIs with Python standard type hints. "
        "It provides automatic interactive OpenAPI docs and strong validation with Pydantic models. "
        "This direct article contains plenty of clean readable body text so no remote extractor is needed.</p>"
        "</article></body></html>"
    )
    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"}),
    )
    fallback = AsyncMock(side_effect=AssertionError("direct fast path must not call keyless extractor"))
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    text_res = await safe_web_fetch.fetch_public_url_text("https://example.com/fastapi")
    assert text_res["extractor"] == "direct"
    assert text_res["url"] == "https://example.com/fastapi"
    assert text_res["title"] == "FastAPI Tutorial"
    assert "modern, fast web framework" in text_res["content"]
    assert text_res["truncated"] is False

    md_res = await safe_web_fetch.fetch_public_url_markdown("https://example.com/fastapi")
    assert md_res["extractor"] == "direct"
    assert md_res["title"] == "FastAPI Tutorial"
    assert md_res["markdown"].startswith("# FastAPI Tutorial\n\n> 来源网址：https://example.com/fastapi\n\n")
    assert "modern, fast web framework" in md_res["markdown"]

    fallback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("content_type", ["image/png", "application/octet-stream", "application/zip"])
async def test_binary_non_pdf_raises_value_error_without_calling_extractor(monkeypatch, content_type):
    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(200, content=b"\x89PNG\r\n\x1a\n", headers={"content-type": content_type}),
    )
    fallback = AsyncMock(side_effect=AssertionError("binary files must not invoke keyless extractors"))
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    with pytest.raises(ValueError, match="二进制文件"):
        await safe_web_fetch.fetch_public_url_text("https://example.com/image.png")
    with pytest.raises(ValueError, match="二进制文件"):
        await safe_web_fetch.fetch_public_url_markdown("https://example.com/image.png")

    fallback.assert_not_awaited()


# ---------------------------------------------------------------------------
# 3. SPA shell, HTTP 403, PDF, and timeout fallbacks
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_spa_shell_falls_back_to_firecrawl_extractor(monkeypatch):
    spa_html = (
        "<!doctype html><html><head><title>SPA Docs</title></head>"
        "<body><div id=\"root\"></div>"
        "<script>window.__BOOT__='" + ("x" * 2000) + "';</script></body></html>"
    )
    assert safe_web_fetch._looks_like_spa_shell(spa_html, "SPA Docs") is True

    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(200, text=spa_html, headers={"content-type": "text/html; charset=utf-8"}),
    )
    fallback = AsyncMock(return_value={
        "url": "https://example.com/spa",
        "title": "Rendered SPA Guide",
        "markdown": "# Rendered SPA Guide\n\nThis **rendered** page explains [React hydration](https://react.dev) in detail.",
        "extractor": "firecrawl",
    })
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    text_res = await safe_web_fetch.fetch_public_url_text("https://example.com/spa")
    assert text_res["extractor"] == "firecrawl"
    assert text_res["title"] == "Rendered SPA Guide"
    assert "rendered page explains React hydration in detail." in text_res["content"]
    assert "https://react.dev" not in text_res["content"]

    md_res = await safe_web_fetch.fetch_public_url_markdown("https://example.com/spa")
    assert md_res["extractor"] == "firecrawl"
    assert md_res["title"] == "Rendered SPA Guide"
    assert md_res["markdown"].startswith("# Rendered SPA Guide\n\n> 来源网址：https://example.com/spa\n\n")
    assert "React hydration" in md_res["markdown"]
    assert fallback.await_count == 2


@pytest.mark.asyncio
async def test_spa_shell_returns_direct_thin_text_when_fallback_returns_none(monkeypatch):
    spa_html = (
        "<html><head><title>Thin App</title></head>"
        "<body><div id=\"root\">Loading app...</div>"
        "<script>" + ("a" * 2000) + "</script></body></html>"
    )
    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(200, text=spa_html, headers={"content-type": "text/html"}),
    )
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", AsyncMock(return_value=None))

    text_res = await safe_web_fetch.fetch_public_url_text("https://example.com/thin")
    assert text_res["extractor"] == "direct"
    assert "Loading app..." in text_res["content"]

    md_res = await safe_web_fetch.fetch_public_url_markdown("https://example.com/thin")
    assert md_res["extractor"] == "direct"
    assert "Loading app..." in md_res["markdown"]


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["http_403", "pdf", "timeout"])
async def test_403_pdf_and_timeout_fallback_for_text_and_markdown(monkeypatch, case):
    def handler(req):
        if case == "http_403":
            return httpx.Response(403, text="Forbidden")
        if case == "pdf":
            return httpx.Response(200, content=b"%PDF-1.7 ...", headers={"content-type": "application/pdf"})
        raise httpx.ReadTimeout("direct read timed out", request=req)

    _install_direct_client(monkeypatch, handler)
    fallback = AsyncMock(return_value={
        "url": "https://example.com/doc",
        "title": "Attention Is All You Need",
        "markdown": "## Abstract\n\nThe dominant sequence transduction models are based on complex recurrent or convolutional networks.",
        "extractor": "parallel",
    })
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    text_res = await safe_web_fetch.fetch_public_url_text("https://example.com/doc")
    assert text_res["extractor"] == "parallel"
    assert text_res["title"] == "Attention Is All You Need"
    assert "dominant sequence transduction models" in text_res["content"]

    md_res = await safe_web_fetch.fetch_public_url_markdown("https://example.com/doc")
    assert md_res["extractor"] == "parallel"
    assert md_res["title"] == "Attention Is All You Need"
    assert "# Attention Is All You Need" in md_res["markdown"]
    assert "dominant sequence transduction models" in md_res["markdown"]
    assert fallback.await_count == 2


@pytest.mark.asyncio
async def test_failed_direct_fetch_reraises_original_error_when_fallback_returns_none(monkeypatch):
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", AsyncMock(return_value=None))

    _install_direct_client(monkeypatch, lambda req: httpx.Response(403, text="Cloudflare block"))
    with pytest.raises(httpx.HTTPStatusError):
        await safe_web_fetch.fetch_public_url_text("https://example.com/blocked")
    with pytest.raises(httpx.HTTPStatusError):
        await safe_web_fetch.fetch_public_url_markdown("https://example.com/blocked")

    _install_direct_client(
        monkeypatch,
        lambda req: httpx.Response(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"}),
    )
    with pytest.raises(ValueError, match="二进制文件"):
        await safe_web_fetch.fetch_public_url_text("https://example.com/paper.pdf")
    with pytest.raises(ValueError, match="二进制文件"):
        await safe_web_fetch.fetch_public_url_markdown("https://example.com/paper.pdf")


@pytest.mark.asyncio
async def test_http_404_does_not_trigger_keyless_fallback(monkeypatch):
    _install_direct_client(monkeypatch, lambda req: httpx.Response(404, text="Not Found"))
    fallback = AsyncMock(side_effect=AssertionError("404 must not trigger remote extractors"))
    monkeypatch.setattr(safe_web_fetch, "extract_public_url_keyless", fallback)

    with pytest.raises(httpx.HTTPStatusError):
        await safe_web_fetch.fetch_public_url_text("https://example.com/missing")
    with pytest.raises(httpx.HTTPStatusError):
        await safe_web_fetch.fetch_public_url_markdown("https://example.com/missing")

    fallback.assert_not_awaited()


# ---------------------------------------------------------------------------
# 4. Extract parsers & extract_public_url_keyless failover
# ---------------------------------------------------------------------------

def test_parse_parallel_extract_structured_and_text_excerpts():
    structured = {
        "structuredContent": {
            "results": [{
                "url": "https://example.com/p1",
                "title": "  Parallel   Article ",
                "full_content": "# Full Page\n\nComplete markdown body from parallel.",
                "excerpts": ["Ignored excerpt"],
            }],
        },
    }
    parsed = providers.parse_parallel_extract(structured, fallback_url="https://example.com/fallback")
    assert parsed == {
        "url": "https://example.com/p1",
        "title": "Parallel Article",
        "markdown": "# Full Page\n\nComplete markdown body from parallel.",
        "extractor": "parallel",
    }

    text_fallback = {
        "content": [{
            "type": "text",
            "text": json.dumps({
                "results": [{
                    "title": "Excerpt Only",
                    "excerpts": ["First section.", "Second section."],
                }],
            }),
        }],
    }
    parsed_excerpts = providers.parse_parallel_extract(text_fallback, fallback_url="https://example.com/fb")
    assert parsed_excerpts == {
        "url": "https://example.com/fb",
        "title": "Excerpt Only",
        "markdown": "First section.\n\nSecond section.",
        "extractor": "parallel",
    }
    assert providers.parse_parallel_extract({}, fallback_url="https://example.com/fb") is None


def test_parse_firecrawl_scrape_top_level_and_nested():
    top_level = json.dumps({
        "markdown": "# Firecrawl Page\n\nScraped markdown content.",
        "metadata": {"title": "Firecrawl Page", "sourceURL": "https://example.com/fc"},
    })
    assert providers.parse_firecrawl_scrape(top_level, fallback_url="https://example.com/fb") == {
        "url": "https://example.com/fc",
        "title": "Firecrawl Page",
        "markdown": "# Firecrawl Page\n\nScraped markdown content.",
        "extractor": "firecrawl",
    }

    nested = json.dumps({
        "success": True,
        "data": {
            "markdown": "Nested markdown body.",
            "metadata": {"title": "Nested Title"},
        },
    })
    assert providers.parse_firecrawl_scrape(nested, fallback_url="https://example.com/fb") == {
        "url": "https://example.com/fb",
        "title": "Nested Title",
        "markdown": "Nested markdown body.",
        "extractor": "firecrawl",
    }
    assert providers.parse_firecrawl_scrape("not json", fallback_url="https://example.com/fb") is None
    assert providers.parse_firecrawl_scrape("{}", fallback_url="https://example.com/fb") is None


def test_parse_exa_fetch_extracts_title_and_strips_url_header():
    raw = "# Deep Learning Notes\nURL: https://example.com/dl\n\nTransformers rely entirely on attention."
    parsed = providers.parse_exa_fetch(raw, fallback_url="https://example.com/dl")
    assert parsed == {
        "url": "https://example.com/dl",
        "title": "Deep Learning Notes",
        "markdown": "# Deep Learning Notes\n\nTransformers rely entirely on attention.",
        "extractor": "exa",
    }
    assert "URL:" not in parsed["markdown"]

    url_first = "URL: https://example.com/u\n\nJust clean body text without a heading."
    parsed_plain = providers.parse_exa_fetch(url_first, fallback_url="https://example.com/u")
    assert parsed_plain == {
        "url": "https://example.com/u",
        "title": "",
        "markdown": "Just clean body text without a heading.",
        "extractor": "exa",
    }
    assert providers.parse_exa_fetch("URL: https://example.com/only-url\n", fallback_url="https://example.com/only-url") is None


def test_parse_tavily_extract_raw_content_and_content_fallback():
    data = {
        "results": [{
            "url": "https://example.com/tav",
            "title": "Tavily Doc",
            "raw_content": "Full raw extracted markdown from Tavily.",
            "content": "Fallback content",
        }],
    }
    assert providers.parse_tavily_extract(data, fallback_url="https://example.com/fb") == {
        "url": "https://example.com/tav",
        "title": "Tavily Doc",
        "markdown": "Full raw extracted markdown from Tavily.",
        "extractor": "tavily",
    }

    fallback_content = {"results": [{"content": "Only content field available."}]}
    assert providers.parse_tavily_extract(fallback_content, fallback_url="https://example.com/fb") == {
        "url": "https://example.com/fb",
        "title": "",
        "markdown": "Only content field available.",
        "extractor": "tavily",
    }
    assert providers.parse_tavily_extract({"results": []}, fallback_url="https://example.com/fb") is None


@pytest.mark.asyncio
async def test_extract_public_url_keyless_failover_on_429_and_wire_schemas(monkeypatch):
    def respond(request):
        host = request.url.host
        payload = json.loads(request.content)
        assert request.headers["user-agent"] == "Maieutor/1.0"
        if host == "search.parallel.ai":
            assert payload["params"] == {"name": "web_fetch", "arguments": {"urls": ["https://example.com/article"]}}
            return httpx.Response(429, text="rate limited", headers={"Retry-After": "45"})
        if host == "mcp.firecrawl.dev":
            assert payload["params"] == {
                "name": "firecrawl_scrape",
                "arguments": {"url": "https://example.com/article", "formats": ["markdown"]},
            }
            # Too short (< 40 chars) -> should continue cascade to exa
            return _mcp_json({"content": [{"type": "text", "text": json.dumps({"markdown": "too short"})}]})
        if host == "mcp.exa.ai":
            assert payload["params"] == {"name": "web_fetch_exa", "arguments": {"urls": ["https://example.com/article"]}}
            return httpx.Response(503, text="upstream unavailable")
        if host == "api.tavily.com":
            assert str(request.url) == "https://api.tavily.com/extract"
            assert request.headers["x-tavily-access-mode"] == "keyless"
            assert payload == {"urls": ["https://example.com/article"]}
            return httpx.Response(200, json={
                "results": [{
                    "url": "https://example.com/article",
                    "title": "Recovered Article",
                    "raw_content": "This is a complete extracted markdown article returned by Tavily keyless extract.",
                }],
            })
        raise AssertionError(f"Unexpected host: {host}")

    requests = _install_provider_client(monkeypatch, respond)
    assert providers.EXTRACT_PROVIDER_IDS == ("parallel", "firecrawl", "exa", "tavily")

    result = await providers.extract_public_url_keyless("https://example.com/article")
    assert result is not None
    assert result["extractor"] == "tavily"
    assert result["title"] == "Recovered Article"
    assert [r.url.host for r in requests] == [
        "search.parallel.ai",
        "mcp.firecrawl.dev",
        "mcp.exa.ai",
        "api.tavily.com",
    ]
    # parallel cooled down for 45s (429 Retry-After), exa cooled down for 30s (503)
    assert providers.default_keyless_pool.is_cooling_down("parallel", now=144.9)
    assert providers.default_keyless_pool.is_cooling_down("exa", now=129.9)

    # Next call at now=100.0 skips cooling-down parallel & exa
    requests.clear()
    result2 = await providers.extract_public_url_keyless("https://example.com/article")
    assert result2 is not None and result2["extractor"] == "tavily"
    assert [r.url.host for r in requests] == ["mcp.firecrawl.dev", "api.tavily.com"]

    # After cooldown expires, parallel becomes eligible again
    assert not providers.default_keyless_pool.is_cooling_down("parallel", now=145.0)


@pytest.mark.asyncio
async def test_extract_honors_optional_api_keys_and_extract_byte_limit(monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "exa-key-1")
    monkeypatch.setenv("PARALLEL_API_KEY", "par-key-1")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-key-1")

    def respond(request):
        host = request.url.host
        if host == "search.parallel.ai":
            assert request.headers["authorization"] == "Bearer par-key-1"
            # Exceed MAX_EXTRACT_RESPONSE_BYTES -> triggers size limit error and failover
            return httpx.Response(200, content=b"x" * (providers.MAX_EXTRACT_RESPONSE_BYTES + 1))
        if host == "mcp.firecrawl.dev":
            assert request.headers["authorization"] == "Bearer fc-key-1"
            return _mcp_json({"isError": True, "content": [{"type": "text", "text": "scrape failed"}]})
        if host == "mcp.exa.ai":
            assert request.url.params["exaApiKey"] == "exa-key-1"
            body = "# Exa Page\nURL: https://example.com/keyed\n\n" + ("Detailed content. " * 4)
            return _mcp_json({"content": [{"type": "text", "text": body}]}, sse=True)
        raise AssertionError(f"Unexpected host: {host}")

    requests = _install_provider_client(monkeypatch, respond)
    res = await providers.extract_public_url_keyless("https://example.com/keyed")
    assert res is not None
    assert res["extractor"] == "exa"
    assert res["title"] == "Exa Page"
    assert "URL:" not in res["markdown"]
    assert [r.url.host for r in requests] == ["search.parallel.ai", "mcp.firecrawl.dev", "mcp.exa.ai"]


@pytest.mark.asyncio
async def test_extract_public_url_keyless_returns_none_never_raises_when_all_fail(monkeypatch):
    _install_provider_client(monkeypatch, lambda req: httpx.Response(503, text="down"))
    assert await providers.extract_public_url_keyless("https://example.com/article") is None


# ---------------------------------------------------------------------------
# 5. turn_runtime fetch_url preview & receipt digests
# ---------------------------------------------------------------------------

def test_digest_result_for_fetch_url_and_web_search_providers():
    assert _digest_result("fetch_url", {
        "url": "https://example.com/paper",
        "title": "Attention Paper",
        "extractor": "parallel",
        "content": "body",
    }) == "网页正文（parallel）：Attention Paper"

    assert _digest_result("fetch_url", {
        "url": "https://example.com/raw",
        "title": "",
        "extractor": "direct",
        "content": "body",
    }) == "网页正文（direct）：https://example.com/raw"

    assert _digest_result("fetch_url", {"error": "blocked"}) == "网页正文：查询失败"

    web_digest = _digest_result("web_search", {
        "results": [
            {"title": "Doc A", "url": "https://a.example", "source_provider": "exa"},
            {"title": "Doc B", "url": "https://b.example", "source_provider": "firecrawl"},
            {"title": "Doc C", "url": "https://c.example", "source_provider": "parallel"},
        ],
    })
    assert web_digest.startswith("网页 3 条（exa/firecrawl）：")
    assert "Doc A" in web_digest

    empty_web = _digest_result("web_search", {"results": []})
    assert empty_web == "网页 0 条：无可展示要点"


@pytest.mark.asyncio
async def test_turn_runtime_fetch_url_started_preview_uses_url():
    turns = 0

    async def stream(provider, codec, body):
        nonlocal turns
        turns += 1
        if turns == 1:
            yield NormalizedEvent("ToolCallDone", {
                "id": "fetch-1",
                "name": "fetch_url",
                "arguments": {"url": "https://docs.python.org/3/library/asyncio.html"},
            })
            yield NormalizedEvent("Stop", {"reason": "tool_use"})
        else:
            yield NormalizedEvent("TextDelta", {"text": "已读取"})
            yield NormalizedEvent("Stop", {"reason": "end"})

    async def executor(name, args):
        return {
            "url": args["url"],
            "title": "asyncio — Asynchronous I/O",
            "content": "asyncio is a library to write concurrent code.",
            "extractor": "parallel",
        }

    provider = SimpleNamespace(
        codec=ChatCompletionsCodec(),
        model="fake-model",
        model_profile=resolve_profile("", "fake-model"),
        record_last_usage=lambda **kwargs: None,
    )
    events = []
    async for event in run_turn(
        provider=provider,
        messages=[{"role": "user", "content": "读取这个链接"}],
        system_prompt="system",
        user_id=1,
        execute=executor,
        enabled_tools={"fetch_url": COACH_READ_TOOLS["fetch_url"]},
        stream_transport=stream,
    ):
        events.append(event)

    started = next(e for e in events if isinstance(e, dict) and e.get("type") == "tool_call_started")
    finished = next(e for e in events if isinstance(e, dict) and e.get("type") == "tool_call_finished")
    assert started["preview"] == "https://docs.python.org/3/library/asyncio.html"
    assert finished["summary"] == "网页正文（parallel）：asyncio — Asynchronous I/O"
