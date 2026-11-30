"""Provider parsing/protocol and failover tests; every HTTP call is mocked."""
from collections import OrderedDict
from datetime import datetime, timezone
from email.utils import format_datetime
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from app.services import web_search_providers as providers


@pytest.fixture(autouse=True)
def isolate_providers(monkeypatch):
    for name in (
        "EXA_API_KEY", "FIRECRAWL_API_KEY", "PARALLEL_API_KEY",
        "TINYFISH_API_KEY", "TAVILY_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    def forbid_network(**kwargs):
        raise AssertionError("Test must install a mock HTTP transport")

    monkeypatch.setattr(providers, "create_public_web_client", forbid_network)
    monkeypatch.setattr(providers.random, "shuffle", lambda items: None)
    monkeypatch.setattr(providers.time, "monotonic", lambda: 100.0)


@pytest.fixture
def mock_http(monkeypatch):
    requests = []
    timeouts = []

    def install(handler):
        def dispatch(request):
            requests.append(request)
            return handler(request)

        def factory(*, timeout):
            timeouts.append(timeout)
            return httpx.AsyncClient(
                transport=httpx.MockTransport(dispatch), timeout=timeout, trust_env=False,
            )

        monkeypatch.setattr(providers, "create_public_web_client", factory)
        return requests, timeouts

    return install


def _result(provider="exa", suffix=""):
    return {
        "title": f"{provider} result", "url": f"https://example.com/{provider}{suffix}",
        "snippet": "Useful summary", "source_provider": provider,
        "score": None, "published_date": None,
    }


def _mcp_response(result, *, sse=False, headers=None):
    envelope = {"jsonrpc": "2.0", "id": 1, "result": result}
    if sse:
        return httpx.Response(
            200, text=f"event: message\ndata: {json.dumps(envelope)}\n\n",
            headers={"content-type": "text/event-stream", **(headers or {})},
        )
    return httpx.Response(200, json=envelope, headers=headers)


def _search_response(provider):
    row = {"url": f"https://example.com/{provider}", "title": f"{provider} result"}
    if provider == "tavily":
        return httpx.Response(200, json={"results": [{**row, "content": "Useful summary"}]})
    if provider == "parallel":
        return _mcp_response({"structuredContent": {
            "results": [{**row, "excerpts": ["Useful summary"]}],
        }})
    if provider == "exa":
        text = (
            f"Title: {row['title']}\nURL: {row['url']}\n"
            "Published: N/A\nHighlights:\nUseful summary"
        )
    elif provider == "firecrawl":
        text = json.dumps({"data": {"web": [{**row, "description": "Useful summary"}]}})
    else:
        text = json.dumps({"results": [{**row, "snippet": "Useful summary"}]})
    return _mcp_response({"content": [{"type": "text", "text": text}]}, sse=True)


@pytest.mark.parametrize("sse", [False, True])
def test_unwrap_mcp_result(sse):
    result = {"content": [{"type": "text", "text": "answer"}]}
    envelope = json.dumps({"jsonrpc": "2.0", "id": 4, "result": result})
    body = envelope
    if sse:
        body = (
            ": keepalive\n\n"
            'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
            "data: not json\n\n"
            f"event: message\ndata: {envelope}\n\n"
            "data: [DONE]\n\n"
        )
    assert providers.unwrap_mcp_result(body) == result


@pytest.mark.parametrize("body", [
    '{"jsonrpc":"2.0","error":{"code":-32000,"message":"failed"}}',
    'event: message\ndata: {"jsonrpc":"2.0","error":{"message":"failed"}}\n\n',
    "not JSON",
    '{"jsonrpc":"2.0","method":"notifications/initialized"}',
    '{"jsonrpc":"2.0","result":[]}',
])
def test_unwrap_mcp_result_rejects_errors_and_missing_results(body):
    with pytest.raises(ValueError):
        providers.unwrap_mcp_result(body)


def test_unwrap_mcp_result_accepts_empty_result_and_no_space_sse():
    assert providers.unwrap_mcp_result('data:{"jsonrpc":"2.0","result":{}}\n') == {}


def test_parse_exa_text_multiline_highlights_and_text():
    results = providers.parse_exa_text(
        "Title: First result\nURL: https://example.com/first\nPublished: 2026-11-25\n"
        "Highlights:\nFirst paragraph.\nSecond paragraph.\n\n---\n\n"
        "URL: https://example.com/second\nTitle: Second result\nPublished: N/A\n"
        "Text: Inline text.\nContinuation."
    )
    assert results == [
        {
            "title": "First result", "url": "https://example.com/first",
            "snippet": "First paragraph.\nSecond paragraph.", "source_provider": "exa",
            "score": None, "published_date": "2026-11-25",
        },
        {
            "title": "Second result", "url": "https://example.com/second",
            "snippet": "Inline text.\nContinuation.", "source_provider": "exa",
            "score": None, "published_date": None,
        },
    ]


def test_parse_exa_clips_snippet_and_skips_blocks_without_urls():
    results = providers.parse_exa_text(
        "Title: No URL\nText: ignore\n\n---\n\n"
        "Title: Long\nURL: https://example.com/long\nText:\n" + "a" * 2000
    )
    assert len(results) == 1
    assert results[0]["snippet"] == "a" * 1600
    assert providers.parse_exa_text("") == []


def test_parse_firecrawl_payload():
    results = providers.parse_firecrawl_payload(json.dumps({"data": {"web": [
        {"url": "https://example.com/firecrawl", "title": "firecrawl result",
         "description": "Useful summary"},
        None, {"title": "Missing URL"},
    ]}}))
    assert results == [_result("firecrawl")]
    assert providers.parse_firecrawl_payload("{}") == []


@pytest.mark.parametrize("structured", [False, True])
def test_parse_parallel_result(structured):
    payload = {"results": [{
        "url": "https://example.com/parallel", "title": "parallel result",
        "publish_date": "2026-11-25", "excerpts": ["First excerpt", "Second excerpt"],
    }]}
    result = (
        {"structuredContent": payload}
        if structured else {"content": [{"type": "text", "text": json.dumps(payload)}]}
    )
    assert providers.parse_parallel_result(result) == [{
        **_result("parallel"), "snippet": "First excerpt\n\nSecond excerpt",
        "published_date": "2026-11-25",
    }]
    assert providers.parse_parallel_result({}) == []


def test_parallel_structured_content_takes_precedence_over_text():
    assert providers.parse_parallel_result({
        "structuredContent": {"results": []},
        "content": [{"type": "text", "text": "not JSON"}],
    }) == []


def test_parse_tinyfish_payload_and_content_fallback():
    results = providers.parse_tinyfish_payload(json.dumps({"results": [
        {"url": "https://example.com/tinyfish", "title": "tinyfish result",
         "snippet": "Useful summary", "content": "Do not use this"},
        {"url": "https://example.com/fallback", "title": "Fallback", "content": "Full content"},
    ]}))
    assert results[0] == _result("tinyfish")
    assert results[1]["snippet"] == "Full content"
    assert providers.parse_tinyfish_payload("{}") == []


def test_parse_tavily_response_and_metadata():
    results = providers.parse_tavily_response({"results": [
        {"url": "https://example.com/tavily", "title": "tavily result",
         "content": "Useful summary", "snippet": "Do not use this", "score": 0.94,
         "published_date": "2026-11-25"},
        {"url": "https://example.com/fallback", "title": "Fallback",
         "snippet": "Alternate snippet", "score": "not numeric"},
    ]})
    assert results[0] == {
        **_result("tavily"), "score": 0.94, "published_date": "2026-11-25",
    }
    assert results[1]["snippet"] == "Alternate snippet"
    assert results[1]["score"] is None
    assert providers.parse_tavily_response({}) == []


@pytest.mark.parametrize("parser,text", [
    (providers.parse_firecrawl_payload, "not json"),
    (providers.parse_firecrawl_payload, '{"data": {"web": {}}}'),
    (providers.parse_tinyfish_payload, "[]"),
    (providers.parse_tinyfish_payload, '{"results":"wrong type"}'),
])
def test_payload_parsers_fail_cleanly_on_malformed_data(parser, text):
    with pytest.raises(ValueError):
        parser(text)


@pytest.mark.parametrize("header,expected", [
    ("120", 120.0), ("12.5", 12.5), ("0", 5.0), ("-20", 5.0),
    (None, 60.0), ("", 60.0), ("nonsense", 60.0), ("NaN", 60.0), ("inf", 60.0),
])
def test_parse_retry_after(header, expected):
    assert providers.parse_retry_after(header) == expected


def test_parse_retry_after_custom_default_and_daily_cap():
    assert providers.parse_retry_after(None, default_seconds=20.0) == 20.0
    assert providers.parse_retry_after(None, default_seconds=1.0) == 5.0
    assert providers.parse_retry_after("10", daily_cap=True) == 1800.0
    assert providers.parse_retry_after(None, daily_cap=True) == 1800.0


def test_parse_retry_after_http_date(monkeypatch):
    now = 1_700_000_000.0
    monkeypatch.setattr(providers.time, "time", lambda: now)
    future = format_datetime(datetime.fromtimestamp(now + 120, tz=timezone.utc), usegmt=True)
    past = format_datetime(datetime.fromtimestamp(now - 120, tz=timezone.utc), usegmt=True)
    assert providers.parse_retry_after(future) == 120.0
    assert providers.parse_retry_after(past) == 5.0


@pytest.mark.asyncio
@pytest.mark.parametrize("provider,url,tool,arguments", [
    ("exa", "https://mcp.exa.ai/mcp", "web_search_exa",
     {"query": "test query", "numResults": 5}),
    ("firecrawl", "https://mcp.firecrawl.dev/v2/mcp", "firecrawl_search",
     {"query": "test query", "limit": 5}),
    ("parallel", "https://search.parallel.ai/mcp", "web_search",
     {"objective": "test query", "search_queries": ["test query"]}),
    ("tinyfish", "https://agent.tinyfish.ai/mcp", "search", {"query": "test query"}),
    ("tavily", "https://api.tavily.com/search", None, None),
])
async def test_provider_endpoints_protocols_and_public_client(
    mock_http, provider, url, tool, arguments,
):
    requests, timeouts = mock_http(lambda request: _search_response(provider))
    results = await providers.KeylessSearchPool().search_provider(
        provider, "test query", limit=5, timeout=3.5,
    )
    assert results == [_result(provider)]
    assert timeouts == [3.5]
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == url
    assert request.headers["user-agent"] == providers.USER_AGENT == "Maieutor/1.0"
    assert request.headers["content-type"] == "application/json"
    assert "authorization" not in request.headers
    assert "x-api-key" not in request.headers
    assert "x-client-name" not in request.headers
    assert all("opencode2" not in value for value in request.headers.values())
    payload = json.loads(request.content)
    if tool is not None:
        assert request.headers["accept"] == "application/json, text/event-stream"
        assert payload["jsonrpc"] == "2.0"
        assert payload["method"] == "tools/call"
        assert payload["params"] == {"name": tool, "arguments": arguments}
    else:
        assert payload == {
            "query": "test query", "search_depth": "basic",
            "chunks_per_source": 3, "max_results": 5,
        }
        assert request.headers["x-tavily-access-mode"] == "keyless"
    if provider == "tinyfish":
        assert request.headers["x-tinyfish-access-mode"] == "keyless"
        assert "mcp-session-id" not in request.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["exa", "firecrawl", "tavily"])
@pytest.mark.parametrize("limit,expected", [(0, 1), (30, 10)])
async def test_provider_limits_are_clamped_in_requests(mock_http, provider, limit, expected):
    requests, _ = mock_http(lambda request: _search_response(provider))
    await providers.KeylessSearchPool().search_provider(provider, "query", limit=limit)
    payload = json.loads(requests[0].content)
    if provider == "tavily":
        assert payload["max_results"] == expected
    else:
        key = "numResults" if provider == "exa" else "limit"
        assert payload["params"]["arguments"][key] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["exa", "firecrawl", "parallel", "tavily"])
@pytest.mark.parametrize("from_env", [False, True])
async def test_optional_provider_keys(mock_http, monkeypatch, provider, from_env):
    key = "test-key +/&"
    if from_env:
        monkeypatch.setenv(f"{provider.upper()}_API_KEY", key)
    else:
        monkeypatch.setenv(f"{provider.upper()}_API_KEY", "do-not-use-env")
    requests, _ = mock_http(lambda request: _search_response(provider))
    await providers.KeylessSearchPool().search_provider(
        provider, "query", api_key="" if from_env else key,
    )
    request = requests[0]
    if provider == "exa":
        assert request.url.params["exaApiKey"] == key
        assert "authorization" not in request.headers
    else:
        assert request.headers["authorization"] == f"Bearer {key}"
    if provider == "tavily":
        assert "x-tavily-access-mode" not in request.headers
        assert "x-client-name" not in request.headers
        assert request.headers["user-agent"] == "Maieutor/1.0"


@pytest.mark.asyncio
@pytest.mark.parametrize("from_env", [False, True])
async def test_tinyfish_keyed_initialize_handshake(mock_http, monkeypatch, from_env):
    key = "tinyfish-test-key"
    if from_env:
        monkeypatch.setenv("TINYFISH_API_KEY", key)

    def respond(request):
        payload = json.loads(request.content)
        if payload["method"] == "initialize":
            return _mcp_response(
                {"protocolVersion": "2025-06-18", "capabilities": {}},
                headers={"mcp-session-id": "session-123"},
            )
        if payload["method"] == "notifications/initialized":
            return httpx.Response(202)
        return _search_response("tinyfish")

    requests, _ = mock_http(respond)
    result = await providers.KeylessSearchPool().search_provider(
        "tinyfish", "query", api_key="" if from_env else key,
    )
    assert result == [_result("tinyfish")]
    assert len(requests) == 3
    payloads = [json.loads(request.content) for request in requests]
    assert [payload["method"] for payload in payloads] == [
        "initialize", "notifications/initialized", "tools/call",
    ]
    assert payloads[0]["params"] == {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "maieutor", "version": "1.0"},
    }
    assert "id" not in payloads[1]
    assert payloads[2]["id"] != payloads[0]["id"]
    assert payloads[2]["params"] == {"name": "search", "arguments": {"query": "query"}}
    assert "mcp-session-id" not in requests[0].headers
    for request in requests:
        assert request.headers["x-api-key"] == key
        assert "x-tinyfish-access-mode" not in request.headers
        assert request.headers["user-agent"] == "Maieutor/1.0"
    for request in requests[1:]:
        assert request.headers["mcp-session-id"] == "session-123"


@pytest.mark.asyncio
async def test_tinyfish_keyed_missing_session_fails_without_search(mock_http):
    requests, _ = mock_http(lambda request: _mcp_response({"capabilities": {}}))
    with pytest.raises(providers.ProviderSearchError, match="mcp-session-id"):
        await providers.KeylessSearchPool().search_provider("tinyfish", "query", api_key="key")
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", providers.STRUCTURED_KEYLESS_PROVIDER_IDS)
@pytest.mark.parametrize("status", [400, 401, 403, 429, 503])
async def test_http_errors_are_normalised(mock_http, provider, status):
    mock_http(lambda request: httpx.Response(
        status, text="Upstream failure", headers={"Retry-After": "17.5"},
    ))
    with pytest.raises(providers.ProviderSearchError) as caught:
        await providers.KeylessSearchPool().search_provider(provider, "query")
    error = caught.value
    assert error.provider == provider
    assert error.status_code == status
    assert error.retry_after == 17.5
    assert error.daily_cap is False


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.consumed = 0
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            self.consumed += 1
            yield chunk

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", providers.STRUCTURED_KEYLESS_PROVIDER_IDS)
async def test_response_size_cap_streams_and_closes_before_decoding(mock_http, provider):
    # Invalid UTF-8 must not be decoded before the full response's size is known.
    stream = _ChunkStream([
        b"\xff" + b"x" * (providers.MAX_MCP_RESPONSE_BYTES - 1),
        b"x",
        b"must not be consumed",
    ])
    mock_http(lambda request: httpx.Response(200, stream=stream))
    with pytest.raises(providers.ProviderSearchError, match="262144 byte size limit") as caught:
        await providers.KeylessSearchPool().search_provider(provider, "query")
    assert caught.value.provider == provider
    assert caught.value.status_code is None
    assert stream.consumed == 2
    assert stream.closed


@pytest.mark.asyncio
async def test_response_size_cap_counts_bytes_not_characters(mock_http):
    text = "é" * (providers.MAX_MCP_RESPONSE_BYTES // 2 + 1)
    mock_http(lambda request: httpx.Response(200, content=text.encode("utf-8")))
    with pytest.raises(providers.ProviderSearchError, match="size limit"):
        await providers.KeylessSearchPool().search_provider("tavily", "query")


@pytest.mark.asyncio
async def test_response_exactly_at_size_cap_is_allowed(mock_http):
    body = b'{"results":[]}'
    body += b" " * (providers.MAX_MCP_RESPONSE_BYTES - len(body))
    mock_http(lambda request: httpx.Response(200, stream=_ChunkStream([body])))
    assert await providers.KeylessSearchPool().search_provider("tavily", "query") == []


@pytest.mark.asyncio
async def test_429_triggers_cooldown_and_http_failover(mock_http):
    def respond(request):
        if request.url.host == "mcp.exa.ai":
            return httpx.Response(429, text="Rate limited", headers={"Retry-After": "25"})
        assert request.url.host == "mcp.firecrawl.dev"
        return _search_response("firecrawl")

    requests, _ = mock_http(respond)
    pool = providers.KeylessSearchPool()
    results = await pool.search_pool("query", preferred_provider="exa", session_key="chat")
    assert results == [_result("firecrawl")]
    assert len(requests) == 2
    assert pool._cooldown_until["exa"] == 125.0
    assert pool._session_provider["chat"] == "firecrawl"
    assert pool.is_cooling_down("exa", now=124.9)
    assert not pool.is_cooling_down("exa", now=125.0)


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["DAILY_CAP reached", "Daily Keyless limit reached"])
async def test_daily_cap_triggers_1800_second_cooldown(mock_http, body):
    def respond(request):
        if request.url.host == "mcp.exa.ai":
            return httpx.Response(429, text=body, headers={"Retry-After": "8"})
        return _search_response("firecrawl")

    mock_http(respond)
    pool = providers.KeylessSearchPool()
    assert await pool.search_pool("query", preferred_provider="exa") == [_result("firecrawl")]
    assert pool._cooldown_until["exa"] == 1900.0


@pytest.mark.asyncio
@pytest.mark.parametrize("status,retry_after,daily_cap,seconds", [
    (429, None, False, 60.0),
    (429, 75.0, False, 75.0),
    (429, 8.0, True, 1800.0),
    (401, 10.0, False, 600.0),
    (403, None, False, 600.0),
    (400, None, False, None),
    (404, None, False, None),
    (500, None, False, 30.0),
    (503, None, False, 30.0),
    (None, None, False, 30.0),
])
async def test_pool_provider_error_cooldowns_and_failover(
    monkeypatch, status, retry_after, daily_cap, seconds,
):
    pool = providers.KeylessSearchPool()
    search = AsyncMock(side_effect=[
        providers.ProviderSearchError(
            "exa", "failure", status_code=status, retry_after=retry_after, daily_cap=daily_cap,
        ),
        [_result("firecrawl")],
    ])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool("query", preferred_provider="exa") == [_result("firecrawl")]
    assert [call.args[0] for call in search.await_args_list] == ["exa", "firecrawl"]
    if seconds is None:
        assert "exa" not in pool._cooldown_until
    else:
        assert pool._cooldown_until["exa"] == 100.0 + seconds
    assert "firecrawl" not in pool._cooldown_until


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [
    httpx.ReadTimeout("timeout"), httpx.ConnectError("unreachable"), ValueError("bad response"),
])
async def test_pool_transport_and_parse_errors_cool_down_and_fail_over(monkeypatch, error):
    pool = providers.KeylessSearchPool()
    search = AsyncMock(side_effect=[error, [_result("firecrawl")]])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool("query", preferred_provider="exa") == [_result("firecrawl")]
    assert pool._cooldown_until["exa"] == 130.0


@pytest.mark.asyncio
async def test_pool_session_stickiness_and_empty_results_without_cooldown(monkeypatch):
    pool = providers.KeylessSearchPool()
    search = AsyncMock(side_effect=[[], [_result("firecrawl")], [_result("firecrawl")]])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool("first", session_key="chat") == [_result("firecrawl")]
    assert await pool.search_pool("second", session_key="chat") == [_result("firecrawl")]
    assert [call.args[0] for call in search.await_args_list] == ["exa", "firecrawl", "firecrawl"]
    assert pool._cooldown_until == {}


@pytest.mark.asyncio
async def test_pool_candidate_order_preferred_sticky_then_random_remaining(monkeypatch):
    pool = providers.KeylessSearchPool()
    pool._session_provider["chat"] = "tinyfish"
    shuffled = []

    def shuffle(items):
        shuffled.append(items[:])
        items.reverse()

    monkeypatch.setattr(providers.random, "shuffle", shuffle)
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool("query", session_key="chat", preferred_provider="parallel") == []
    assert shuffled == [["exa", "firecrawl", "tavily", "ddgs"]]
    assert [call.args[0] for call in search.await_args_list] == [
        "parallel", "tinyfish", "ddgs", "tavily", "firecrawl", "exa",
    ]


@pytest.mark.asyncio
async def test_pool_excludes_invalid_duplicate_and_cooling_candidates(monkeypatch):
    pool = providers.KeylessSearchPool()
    pool._session_provider["chat"] = "parallel"
    pool.mark_cooldown("exa", 60)
    excluded = {"tinyfish", "unknown"}
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool(
        "query", session_key="chat", preferred_provider="parallel", exclude=excluded,
    ) == []
    assert [call.args[0] for call in search.await_args_list] == ["parallel", "firecrawl", "tavily", "ddgs"]
    assert excluded == {"tinyfish", "unknown"}
    search.reset_mock()
    assert await pool.search_pool("query", preferred_provider="unknown", exclude=set(
        providers.KEYLESS_PROVIDER_IDS,
    )) == []
    search.assert_not_awaited()


@pytest.mark.asyncio
async def test_pool_skips_cooling_or_excluded_sticky_and_preferred(monkeypatch):
    pool = providers.KeylessSearchPool()
    pool._session_provider["chat"] = "tinyfish"
    pool.mark_cooldown("tinyfish", 10)
    search = AsyncMock(return_value=[_result("firecrawl")])
    monkeypatch.setattr(pool, "search_provider", search)
    await pool.search_pool("query", session_key="chat", preferred_provider="exa", exclude={"exa"})
    assert search.await_args.args[0] == "firecrawl"


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_first", [False, True])
async def test_pool_returns_empty_if_any_provider_succeeded_empty(monkeypatch, empty_first):
    pool = providers.KeylessSearchPool()
    error = providers.ProviderSearchError("exa", "failure", status_code=500)
    search = AsyncMock(side_effect=[[], error] if empty_first else [error, []])
    monkeypatch.setattr(pool, "search_provider", search)
    assert await pool.search_pool(
        "query", preferred_provider="exa", exclude={"parallel", "tinyfish", "tavily", "ddgs"},
    ) == []


@pytest.mark.asyncio
async def test_pool_raises_last_error_when_every_attempt_failed(monkeypatch):
    pool = providers.KeylessSearchPool()
    last_error = ValueError("last response malformed")
    search = AsyncMock(side_effect=[httpx.ConnectError("first"), last_error])
    monkeypatch.setattr(pool, "search_provider", search)
    with pytest.raises(ValueError) as caught:
        await pool.search_pool("query", exclude={"parallel", "tinyfish", "tavily", "ddgs"})
    assert caught.value is last_error


@pytest.mark.asyncio
async def test_pool_forwards_tavily_key_and_truncates_results(monkeypatch):
    pool = providers.KeylessSearchPool()
    search = AsyncMock(return_value=[_result("tavily", "/1"), _result("tavily", "/2")])
    monkeypatch.setattr(pool, "search_provider", search)
    results = await pool.search_pool(
        "query", limit=1, timeout=4.0, preferred_provider="tavily", tavily_api_key="key",
    )
    assert results == [_result("tavily", "/1")]
    search.assert_awaited_once_with("tavily", "query", limit=1, timeout=4.0, api_key="key")


@pytest.mark.asyncio
async def test_pool_session_map_is_bounded_and_lru(monkeypatch):
    pool = providers.KeylessSearchPool()
    monkeypatch.setattr(pool, "search_provider", AsyncMock(return_value=[_result()]))
    for i in range(512):
        await pool.search_pool("query", session_key=f"session-{i}")
    await pool.search_pool("query", session_key="session-0")
    await pool.search_pool("query", session_key="session-512")
    assert isinstance(pool._session_provider, OrderedDict)
    assert len(pool._session_provider) == 512
    assert "session-0" in pool._session_provider
    assert "session-1" not in pool._session_provider
    assert next(reversed(pool._session_provider)) == "session-512"


def test_pool_cooldown_clock_and_reset():
    pool = providers.KeylessSearchPool()
    pool.mark_cooldown("exa", 10.0, now=500.0)
    assert pool.is_cooling_down("exa", now=509.9)
    assert not pool.is_cooling_down("exa", now=510.0)
    pool.mark_cooldown("tavily", 10.0)
    pool._session_provider["chat"] = "tavily"
    pool.reset_state()
    assert pool._cooldown_until == {}
    assert pool._session_provider == {}
    assert not pool.is_cooling_down("tavily")


@pytest.mark.asyncio
async def test_single_provider_rejects_unknown_provider():
    with pytest.raises(ValueError, match="Unknown keyless search provider"):
        await providers.KeylessSearchPool().search_provider("unknown", "query")


@pytest.mark.asyncio
async def test_convenience_coroutines_forward_arguments(monkeypatch):
    pool = providers.KeylessSearchPool()
    single = AsyncMock(return_value=[_result("exa")])
    pooled = AsyncMock(return_value=[_result("tavily")])
    monkeypatch.setattr(pool, "search_provider", single)
    monkeypatch.setattr(pool, "search_pool", pooled)
    monkeypatch.setattr(providers, "default_keyless_pool", pool)
    assert await providers.search_single_keyless_provider(
        "exa", "query", limit=2, timeout=3.0, api_key="key",
    ) == [_result("exa")]
    single.assert_awaited_once_with("exa", "query", limit=2, timeout=3.0, api_key="key")
    assert await providers.search_keyless_pool(
        "query", limit=3, timeout=4.0, session_key="chat", preferred_provider="tavily",
        exclude={"exa"}, tavily_api_key="key", providers=("tavily", "ddgs"),
    ) == [_result("tavily")]
    pooled.assert_awaited_once_with(
        "query", limit=3, timeout=4.0, session_key="chat", preferred_provider="tavily",
        exclude={"exa"}, tavily_api_key="key", providers=("tavily", "ddgs"),
    )


def test_parse_ddgs_results_normalises_fields():
    rows = [
        {"title": "  FastAPI \n Docs ", "href": "https://fastapi.tiangolo.com/", "body": "Modern Python web framework."},
        {"title": "Invalid URL", "href": "ftp://example.com/file", "body": "skip"},
    ]
    parsed = providers.parse_ddgs_results(rows)
    assert parsed == [{
        "title": "FastAPI Docs",
        "url": "https://fastapi.tiangolo.com/",
        "snippet": "Modern Python web framework.",
        "source_provider": "ddgs",
        "score": None,
        "published_date": None,
    }]


@pytest.mark.asyncio
async def test_ddgs_retries_explicit_backends_when_auto_returns_empty(monkeypatch):
    calls = []

    class FakeDDGS:
        def __init__(self, timeout=5):
            self.timeout = timeout

        def text(self, query, *, max_results=10, backend="auto"):
            calls.append((query, max_results, backend, self.timeout))
            if backend == "auto":
                return []
            return [{"title": "Google Hit", "href": "https://example.com/hit", "body": "Snippet"}]

    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=FakeDDGS))
    results = await providers.KeylessSearchPool().search_provider("ddgs", "FastAPI", limit=3, timeout=9.0)
    assert len(results) == 1
    assert results[0]["source_provider"] == "ddgs"
    assert results[0]["url"] == "https://example.com/hit"
    assert calls == [
        ("FastAPI", 3, "auto", 9),
        ("FastAPI", 3, "google,bing,yahoo,duckduckgo", 9),
    ]


@pytest.mark.asyncio
async def test_ddgs_raises_provider_error_on_rate_limit(monkeypatch):
    class FailingDDGS:
        def __init__(self, timeout=5):
            pass

        def text(self, *_args, **_kwargs):
            raise RuntimeError("HTTP 429 ratelimit")

    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=FailingDDGS))
    with pytest.raises(providers.ProviderSearchError) as caught:
        await providers.KeylessSearchPool().search_provider("ddgs", "FastAPI")
    assert caught.value.provider == "ddgs"
    assert caught.value.status_code == 429


@pytest.mark.asyncio
async def test_pool_respects_providers_subset(monkeypatch):
    pool = providers.KeylessSearchPool()
    search = AsyncMock(return_value=[])
    monkeypatch.setattr(pool, "search_provider", search)
    await pool.search_pool("query", providers=providers.STRUCTURED_KEYLESS_PROVIDER_IDS)
    called = {call.args[0] for call in search.await_args_list}
    assert "ddgs" not in called
    assert called == set(providers.STRUCTURED_KEYLESS_PROVIDER_IDS)


@pytest.mark.asyncio
async def test_search_provider_rotates_keys_on_quota_exhaustion_and_remembers_cooldown(mock_http):
    pool = providers.KeylessSearchPool()
    seen_auth: list[str] = []

    def handler(request):
        auth = request.headers.get("Authorization", "")
        seen_auth.append(auth)
        if auth == "Bearer tvly-key-1":
            return httpx.Response(432, json={"detail": "This request exceeds your plan's set usage limit."})
        return _search_response("tavily")

    mock_http(handler)
    first = await pool.search_provider("tavily", "FastAPI", api_keys=["tvly-key-1", "tvly-key-2"])
    assert len(first) == 1
    assert seen_auth == ["Bearer tvly-key-1", "Bearer tvly-key-2"]

    # Next request skips cooling-down key-1 and uses key-2 immediately.
    second = await pool.search_provider("tavily", "FastAPI 2", api_keys=["tvly-key-1", "tvly-key-2"])
    assert len(second) == 1
    assert seen_auth == ["Bearer tvly-key-1", "Bearer tvly-key-2", "Bearer tvly-key-2"]


@pytest.mark.asyncio
async def test_search_provider_rotates_mcp_keys_for_other_search_providers(mock_http):
    pool = providers.KeylessSearchPool()
    seen_urls: list[str] = []

    def handler(request):
        url_str = str(request.url)
        seen_urls.append(url_str)
        if "exaApiKey=exa-key-1" in url_str:
            return httpx.Response(429, text="quota exceeded")
        return _search_response("exa")

    mock_http(handler)
    results = await pool.search_provider("exa", "RAG", api_keys=["exa-key-1", "exa-key-2"])
    assert len(results) == 1
    assert any("exaApiKey=exa-key-1" in u for u in seen_urls)
    assert any("exaApiKey=exa-key-2" in u for u in seen_urls)
