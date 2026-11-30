import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.services.search_quality import canonicalize_url, enhance_search_results, score_source_credibility
from app.services.web_search import (
    SearchProviderSettings,
    WebSearchResult,
    parse_bing_html,
    parse_bing_rss,
    parse_duckduckgo_html,
    search_web,
)


def test_parse_duckduckgo_html_extracts_result_links():
    html = """
    <html><body>
      <div class="result">
        <a class="result__a" href="/l/?kh=-1&amp;uddg=https%3A%2F%2Fexample.com%2Fpost">
          Example Result
        </a>
        <a class="result__snippet">A concise summary of the page.</a>
      </div>
    </body></html>
    """

    results = parse_duckduckgo_html(html)

    assert len(results) == 1
    assert results[0].title == "Example Result"
    assert results[0].url == "https://example.com/post"
    assert results[0].snippet == "A concise summary of the page."


def test_parse_bing_html_extracts_result_links():
    html = """
    <html><body>
      <ol id="b_results">
        <li class="b_algo">
          <h2><a href="https://example.com/bing">Bing Result</a></h2>
          <div class="b_caption"><p>A concise Bing summary.</p></div>
        </li>
      </ol>
    </body></html>
    """

    results = parse_bing_html(html)

    assert len(results) == 1
    assert results[0].title == "Bing Result"
    assert results[0].url == "https://example.com/bing"
    assert results[0].snippet == "A concise Bing summary."


def test_parse_bing_rss_extracts_result_links():
    xml = """
    <rss version="2.0">
      <channel>
        <item>
          <title>Bing RSS Result</title>
          <link>https://example.com/rss</link>
          <description>A concise RSS summary.</description>
        </item>
      </channel>
    </rss>
    """

    results = parse_bing_rss(xml)

    assert len(results) == 1
    assert results[0].title == "Bing RSS Result"
    assert results[0].url == "https://example.com/rss"
    assert results[0].snippet == "A concise RSS summary."


def test_canonicalize_url_removes_tracking_params_and_fragment():
    assert (
        canonicalize_url("https://www.example.com/path/?utm_source=x&b=2&a=1#section")
        == "https://example.com/path?a=1&b=2"
    )


def test_enhance_search_results_merges_duplicates_and_preserves_providers():
    results = enhance_search_results(
        [
            WebSearchResult(
                title="Mnemox Docs - Official",
                url="https://docs.tavily.com/search?utm_source=newsletter",
                snippet="Official Tavily search documentation.",
                source_provider="tavily",
                score=0.8,
            ),
            WebSearchResult(
                title="Mnemox Docs",
                url="https://docs.tavily.com/search/",
                snippet="Duplicate from local fallback.",
                source_provider="bing",
            ),
        ],
        limit=5,
    )

    assert len(results) == 1
    assert results[0].canonical_url == "https://docs.tavily.com/search"
    assert set(results[0].merged_from_providers) == {"tavily", "bing"}


def test_enhance_search_results_prioritizes_official_sources():
    results = enhance_search_results(
        [
            WebSearchResult(
                title="Unofficial Python guide",
                url="https://random-blog.example/python",
                snippet="A long blog summary about Python docs and examples.",
                source_provider="bing",
                score=0.9,
            ),
            WebSearchResult(
                title="Python documentation",
                url="https://docs.python.org/3/tutorial/",
                snippet="The official Python tutorial documentation.",
                source_provider="duckduckgo",
                score=0.6,
            ),
        ],
        limit=5,
    )

    assert results[0].url == "https://docs.python.org/3/tutorial/"
    assert score_source_credibility(results[0].url) > score_source_credibility(results[1].url)


def test_enhance_search_results_applies_provider_bonuses():
    def rank(provider):
        return enhance_search_results([
            WebSearchResult(
                title="Example source",
                url="https://example.com/source",
                snippet="A useful source summary.",
                source_provider=provider,
                score=0.5,
            )
        ])[0].rank_score

    baseline = rank("bing")
    for provider, bonus in {
        "tavily": 0.03,
        "exa": 0.03,
        "parallel": 0.03,
        "firecrawl": 0.025,
        "tinyfish": 0.025,
        "duckduckgo": 0.01,
        "provider_hosted": 0.01,
    }.items():
        assert abs(rank(provider) - baseline - bonus) < 0.00001, provider


class WebSearchProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_web_uses_tavily_first_when_enabled(self):
        settings = SearchProviderSettings(
            enabled=True,
            provider="tavily",
            tavily_api_key="tvly-test",
            tavily_max_results=8,
            tavily_search_depth="advanced",
            tavily_chunks_per_source=3,
            fallback_enabled=True,
        )

        async def fake_tavily(*args, **kwargs):
            return [
                {
                    "title": "Tavily Result",
                    "url": "https://example.com/tavily",
                    "snippet": "Structured Tavily snippet",
                    "source_provider": "tavily",
                }
            ]

        with patch("app.services.web_search._search_tavily", AsyncMock(side_effect=fake_tavily)) as tavily_mock:
            results = await search_web("mnemox latest", settings=settings, limit=5)

        self.assertEqual(results[0].title, "Tavily Result")
        self.assertEqual(results[0].source_provider, "tavily")
        self.assertEqual(results[0].source_domain, "example.com")
        tavily_mock.assert_awaited_once()

    async def test_search_web_falls_back_to_local_search_when_tavily_fails(self):
        settings = SearchProviderSettings(
            enabled=True,
            provider="tavily",
            tavily_api_key="tvly-test",
            fallback_enabled=True,
        )

        duckduckgo_response = httpx.Response(
            200,
            text="""
            <html><body>
              <a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.com%2Ffallback">Fallback Result</a>
              <a class="result__snippet">Local fallback snippet.</a>
            </body></html>
            """,
            request=httpx.Request("GET", "https://html.duckduckgo.com/html/"),
        )

        class FakeClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def get(self, *_args, **_kwargs):
                return duckduckgo_response

        with (
            patch("app.services.web_search._search_tavily", AsyncMock(side_effect=httpx.HTTPError("boom"))),
            patch("app.services.web_search._search_keyless_pool", AsyncMock(return_value=[])),
            patch("app.services.web_search.httpx.AsyncClient", return_value=FakeClient()),
        ):
            results = await search_web("mnemox latest", settings=settings, limit=5)

        self.assertEqual(results[0].title, "Fallback Result")
        self.assertEqual(results[0].source_provider, "duckduckgo")


class KeylessSearchRoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.result = {
            "title": "Keyless result",
            "url": "https://example.com/keyless",
            "snippet": "A structured search result.",
            "source_provider": "exa",
        }
        for name, target in (
            ("single", "_search_keyless_single"),
            ("pool", "_search_keyless_pool"),
            ("tavily", "_search_tavily"),
            ("local", "_search_local_public_web"),
        ):
            patcher = patch(f"app.services.web_search.{target}", AsyncMock(return_value=[]))
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    async def test_auto_without_tavily_key_uses_keyless_pool(self):
        self.pool.return_value = [self.result]

        results = await search_web(
            "Python docs", limit=20, session_key="conv:42",
            settings={"provider": "auto", "enabled": False, "timeout_seconds": 6.5},
        )

        self.assertEqual(results[0].source_provider, "exa")
        self.assertIsNotNone(results[0].rank_score)
        self.pool.assert_awaited_once_with(
            "Python docs", limit=10, timeout=6.5, session_key="conv:42", exclude=None,
            providers=("exa", "firecrawl", "parallel", "tinyfish", "tavily"),
        )
        self.local.assert_not_awaited()
        self.tavily.assert_not_awaited()
        self.single.assert_not_awaited()

    async def test_random_uses_pool_even_when_paid_tavily_is_available(self):
        self.pool.return_value = [self.result]

        results = await search_web("Python docs", settings={
            "provider": "random", "enabled": True, "tavily_api_key": "tvly-test",
        })

        self.assertEqual(results[0].source_provider, "exa")
        self.assertIsNone(self.pool.await_args.kwargs["exclude"])
        self.tavily.assert_not_awaited()
        self.single.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_auto_prefers_paid_tavily_when_enabled(self):
        self.tavily.return_value = [{**self.result, "source_provider": "tavily"}]

        results = await search_web("Python docs", settings={
            "provider": "auto", "enabled": True, "tavily_api_key": "tvly-test",
        })

        self.assertEqual(results[0].source_provider, "tavily")
        self.tavily.assert_awaited_once()
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_auto_excludes_paid_tavily_after_empty_result_or_failure(self):
        self.pool.return_value = [self.result]
        for failure in (None, RuntimeError("paid search unavailable")):
            with self.subTest(failure=failure):
                self.tavily.side_effect = failure
                self.pool.reset_mock()

                results = await search_web("Python docs", settings={
                    "provider": "auto", "enabled": True, "tavily_api_key": "tvly-test",
                    "fallback_enabled": False,
                })

                self.assertEqual(results[0].source_provider, "exa")
                self.assertEqual(self.pool.await_args.kwargs["exclude"], {"tavily"})
        self.local.assert_not_awaited()

    async def test_explicit_exa_uses_single_provider(self):
        self.single.return_value = [self.result]

        results = await search_web(
            "Python docs", limit=3,
            settings={"provider": "exa", "timeout_seconds": 4.0},
        )

        self.assertEqual(results[0].source_provider, "exa")
        self.single.assert_awaited_once_with("exa", "Python docs", limit=3, timeout=4.0)
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_other_explicit_keyless_providers_are_supported_and_normalized(self):
        for provider in ("firecrawl", "parallel", "tinyfish"):
            with self.subTest(provider=provider):
                self.single.return_value = [{**self.result, "source_provider": provider}]
                self.single.reset_mock()

                results = await search_web("Python docs", settings={"provider": f" {provider.upper()} "})

                self.assertEqual(results[0].source_provider, provider)
                self.single.assert_awaited_once_with(provider, "Python docs", limit=5, timeout=12.0)
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_explicit_provider_fails_over_to_pool_excluding_itself(self):
        self.pool.return_value = [{**self.result, "source_provider": "parallel"}]
        for provider in ("exa", "tavily"):
            for failure in (None, RuntimeError("provider unavailable")):
                with self.subTest(provider=provider, failure=failure):
                    self.single.side_effect = failure
                    self.pool.reset_mock()

                    results = await search_web(
                        "Python docs", session_key="conv:9",
                        settings={"provider": provider, "fallback_enabled": True},
                    )

                    self.assertEqual(results[0].source_provider, "parallel")
                    self.pool.assert_awaited_once_with(
                        "Python docs", limit=5, timeout=12.0, session_key="conv:9", exclude={provider},
                    )
        self.local.assert_not_awaited()

    async def test_explicit_provider_raises_without_fallback(self):
        self.single.side_effect = RuntimeError("provider unavailable")
        for provider in ("exa", "tavily"):
            with self.subTest(provider=provider):
                with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
                    await search_web("Python docs", settings={
                        "provider": provider, "fallback_enabled": False,
                    })
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_explicit_provider_returns_empty_without_fallback(self):
        for provider in ("exa", "tavily"):
            with self.subTest(provider=provider):
                results = await search_web("Python docs", settings={
                    "provider": provider, "fallback_enabled": False,
                })
                self.assertEqual(results, [])
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_explicit_tavily_without_key_uses_keyless_single(self):
        self.single.return_value = [{**self.result, "source_provider": "tavily"}]

        results = await search_web("Python docs", settings={"provider": "tavily", "enabled": False})

        self.assertEqual(results[0].source_provider, "tavily")
        self.single.assert_awaited_once_with("tavily", "Python docs", limit=5, timeout=12.0)
        self.tavily.assert_not_awaited()
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_explicit_tavily_with_key_uses_paid_search_despite_legacy_enabled_flag(self):
        self.tavily.return_value = [{**self.result, "source_provider": "tavily"}]

        results = await search_web("Python docs", settings={
            "provider": "tavily", "enabled": False, "tavily_api_key": "tvly-test",
        })

        self.assertEqual(results[0].source_provider, "tavily")
        self.tavily.assert_awaited_once()
        self.single.assert_not_awaited()
        self.pool.assert_not_awaited()

    async def test_local_fallback_skips_all_keyless_and_paid_providers(self):
        self.local.return_value = [WebSearchResult(
            title="Local result", url="https://example.com/local", source_provider="duckduckgo",
        )]

        results = await search_web("Python docs", settings={
            "provider": "local_fallback", "enabled": True, "tavily_api_key": "tvly-test",
            "fallback_enabled": False, "timeout_seconds": 3.0,
        })

        self.assertEqual(results[0].source_provider, "duckduckgo")
        self.local.assert_awaited_once_with("Python docs", limit=5, timeout=3.0)
        self.pool.assert_not_awaited()
        self.single.assert_not_awaited()
        self.tavily.assert_not_awaited()

    async def test_pool_empty_or_failure_uses_final_local_fallback(self):
        self.local.return_value = [WebSearchResult(
            title="Local result", url="https://example.com/local", source_provider="duckduckgo",
        )]
        for provider in ("auto", "random", "exa", "tavily"):
            for failure in (None, RuntimeError("pool unavailable")):
                with self.subTest(provider=provider, failure=failure):
                    self.pool.side_effect = failure
                    self.local.reset_mock()

                    results = await search_web("Python docs", settings={
                        "provider": provider, "fallback_enabled": True,
                    })

                    self.assertEqual(results[0].source_provider, "duckduckgo")
                    self.local.assert_awaited_once()

    async def test_pool_empty_or_failure_respects_disabled_local_fallback(self):
        for provider in ("auto", "random"):
            with self.subTest(provider=provider):
                self.pool.side_effect = None
                results = await search_web("Python docs", settings={
                    "provider": provider, "fallback_enabled": False,
                })
                self.assertEqual(results, [])

                self.pool.side_effect = RuntimeError("pool unavailable")
                with self.assertRaisesRegex(RuntimeError, "pool unavailable"):
                    await search_web("Python docs", settings={
                        "provider": provider, "fallback_enabled": False,
                    })
        self.local.assert_not_awaited()

    async def test_unknown_provider_uses_auto_and_effective_timeout(self):
        self.pool.return_value = [self.result]

        results = await search_web(
            "Python docs", timeout=7.0, settings={"provider": "invalid", "timeout_seconds": 0},
        )

        self.assertEqual(results[0].source_provider, "exa")
        self.pool.assert_awaited_once_with(
            "Python docs", limit=5, timeout=7.0, session_key=None, exclude=None,
            providers=("exa", "firecrawl", "parallel", "tinyfish", "tavily"),
        )
        self.local.assert_not_awaited()

    async def test_explicit_ddgs_provider_calls_single_and_skips_pool(self):
        self.single.return_value = [{**self.result, "source_provider": "ddgs"}]

        results = await search_web("Python docs", settings={"provider": "ddgs", "fallback_enabled": False})

        self.assertEqual(results[0].source_provider, "ddgs")
        self.single.assert_awaited_once_with("ddgs", "Python docs", limit=5, timeout=12.0)
        self.pool.assert_not_awaited()
        self.local.assert_not_awaited()

    async def test_auto_falls_back_to_ddgs_before_local_html(self):
        self.pool.return_value = []
        self.single.return_value = [{**self.result, "source_provider": "ddgs"}]

        results = await search_web("Python docs", settings={"provider": "auto", "fallback_enabled": True})

        self.assertEqual(results[0].source_provider, "ddgs")
        self.pool.assert_awaited_once()
        self.single.assert_awaited_once_with("ddgs", "Python docs", limit=5, timeout=12.0)
        self.local.assert_not_awaited()


class CoachWebSearchCacheTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = {"coach_web_search_enabled": True, "provider": "exa"}
        self.results = [WebSearchResult(
            title="Coach source", url="https://example.com/coach", source_provider="exa",
        )]
        self.db = AsyncMock()
        self.db.__aenter__.return_value = self.db
        self.db.__aexit__.return_value = False
        for name, target, kwargs in (
            ("sessions", "app.database.async_session_maker", {"return_value": self.db}),
            ("search", "app.services.web_search.search_web", {"new": AsyncMock(return_value=self.results)}),
            ("cached", "app.services.search_cache_service.get_cached_search_results", {"new": AsyncMock(return_value=None)}),
            ("store", "app.services.search_cache_service.store_search_results", {"new": AsyncMock()}),
        ):
            patcher = patch(target, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    async def run_tool(self, *, conversation_id=42):
        from app.services.coach_tools import execute_coach_read_tool

        return await execute_coach_read_tool(
            7, "web_search", {"query": "Python docs", "limit": 3},
            conversation_id=conversation_id, search_settings=self.settings,
        )

    async def test_coach_uses_cache_and_passes_conversation_session_key(self):
        result = await self.run_tool()

        self.assertEqual(result["results"][0]["source_provider"], "exa")
        self.sessions.assert_called_once_with()
        self.search.assert_awaited_once_with(
            "Python docs", limit=3, timeout=8.0, session_key="conv:42",
            settings={**self.settings, "enabled": False, "fallback_enabled": True},
        )
        self.assertEqual(self.cached.await_args.args[1], 7)
        self.store.assert_awaited_once()
        self.db.commit.assert_awaited_once()

    async def test_coach_cache_hit_skips_direct_search(self):
        self.cached.return_value = self.results

        result = await self.run_tool()

        self.assertEqual(result["results"][0]["title"], "Coach source")
        self.search.assert_not_awaited()
        self.store.assert_not_awaited()
        self.db.commit.assert_awaited_once()

    async def test_coach_without_conversation_uses_none_session_key(self):
        self.settings.update(tavily_api_key="tvly-test", fallback_enabled=False)

        await self.run_tool(conversation_id=None)

        kwargs = self.search.await_args.kwargs
        self.assertIsNone(kwargs["session_key"])
        self.assertTrue(kwargs["settings"]["enabled"])
        self.assertFalse(kwargs["settings"]["fallback_enabled"])

    async def test_coach_search_works_if_cache_session_cannot_open(self):
        self.sessions.side_effect = RuntimeError("database unavailable")

        result = await self.run_tool()

        self.assertEqual(result["results"][0]["title"], "Coach source")
        self.search.assert_awaited_once_with(
            "Python docs", limit=3, session_key="conv:42",
            settings={**self.settings, "enabled": False, "fallback_enabled": True},
        )
        self.db.commit.assert_not_awaited()

    async def test_coach_search_works_if_cache_session_cannot_enter(self):
        self.db.__aenter__.side_effect = RuntimeError("database not initialized")

        result = await self.run_tool()

        self.assertEqual(result["results"][0]["title"], "Coach source")
        self.search.assert_awaited_once()
        self.db.commit.assert_not_awaited()

    async def test_coach_returns_fetched_results_if_cache_commit_fails(self):
        self.db.commit.side_effect = RuntimeError("cache commit failed")

        result = await self.run_tool()

        self.assertEqual(result["results"][0]["title"], "Coach source")
        self.search.assert_awaited_once()
        self.db.__aexit__.assert_awaited_once()

    async def test_coach_preserves_search_errors_without_repeating_search(self):
        self.search.side_effect = RuntimeError("search unavailable")

        with self.assertRaisesRegex(RuntimeError, "search unavailable"):
            await self.run_tool()

        self.search.assert_awaited_once()
        self.db.commit.assert_not_awaited()
