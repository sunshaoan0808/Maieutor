import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.models.ai_settings import AIProviderSetting
from app.models.search_settings import AISearchSettings
from app.routers.ai_settings import (
    SearchSettingsUpdate,
    SearchTestRequest,
    _search_settings_to_out,
    _to_out,
    test_web_search_settings as run_search_settings_test,
)
from app.ai.factory import AIProviderFactory
from app.services.search_settings_service import (
    SEARCH_PROVIDERS, normalize_search_settings, search_settings_for_request, search_settings_to_dict,
)
from app.services.web_search import WebSearchResult
from app.utils.secret_crypto import encrypt_secret


class SearchSettingsTests(unittest.TestCase):
    def test_request_search_choice_is_local_and_cannot_enable_global_search(self):
        saved = normalize_search_settings({"provider": "exa", "coach_web_search_enabled": False})
        selected = search_settings_for_request(saved, mode="app_search", provider_name="firecrawl")
        self.assertEqual((selected["default_mode"], selected["provider"]), ("app_search", "firecrawl"))
        self.assertFalse(selected["coach_web_search_enabled"])
        self.assertEqual(saved["provider"], "exa")

    def test_normalize_search_settings_accepts_all_search_providers(self):
        providers = {"auto", "random", "exa", "firecrawl", "parallel", "tinyfish", "tavily", "ddgs", "local_fallback"}
        self.assertEqual(SEARCH_PROVIDERS, providers)
        for provider in providers:
            with self.subTest(provider=provider):
                self.assertEqual(normalize_search_settings({"provider": provider})["provider"], provider)

    def test_normalize_search_settings_uses_auto_for_invalid_provider(self):
        for provider in ("unsupported", "duckduckgo", "", None):
            with self.subTest(provider=provider):
                self.assertEqual(normalize_search_settings({"provider": provider})["provider"], "auto")

    def test_search_test_request_accepts_optional_provider(self):
        self.assertIsNone(SearchTestRequest().provider)
        self.assertIsNone(SearchTestRequest(provider=None).provider)
        self.assertEqual(SearchTestRequest(provider="exa").provider, "exa")

    def test_default_search_settings_use_auto_with_fallback(self):
        data = search_settings_to_dict(None)

        self.assertFalse(data["enabled"])
        self.assertEqual(data["default_mode"], "auto")
        self.assertEqual(data["provider"], "auto")
        self.assertEqual(data["tavily_search_depth"], "advanced")
        self.assertEqual(data["tavily_max_results"], 8)
        self.assertEqual(data["tavily_chunks_per_source"], 3)
        self.assertTrue(data["fallback_enabled"])

    def test_search_settings_output_masks_tavily_key(self):
        row = AISearchSettings(
            user_id=1,
            enabled=True,
            provider="tavily",
            tavily_api_key=encrypt_secret("tvly-secret-key"),
            tavily_max_results=8,
        )

        out = _search_settings_to_out(row)

        self.assertEqual(out.provider, "tavily")
        self.assertEqual(out.tavily_api_key_masked, "tvl****-key")
        self.assertEqual(out.provider_api_keys_masked, {"tavily": ["tvl****-key"]})

    def test_search_settings_supports_multi_key_and_multi_provider_roundtrip(self):
        from app.services.search_settings_service import decode_provider_api_keys, encode_provider_api_keys

        encoded = encode_provider_api_keys({
            "tavily": ["tvly-first-1111", "tvly-second-2222"],
            "exa": ["exa-first-3333", "exa-second-4444"],
        })
        decoded = decode_provider_api_keys(encoded)
        self.assertEqual(decoded, {
            "tavily": ["tvly-first-1111", "tvly-second-2222"],
            "exa": ["exa-first-3333", "exa-second-4444"],
        })

        row = AISearchSettings(
            user_id=1,
            enabled=True,
            provider="auto",
            tavily_api_key=encrypt_secret(encoded),
        )
        out = _search_settings_to_out(row)
        self.assertEqual(out.tavily_api_key_masked, "tvl****1111 (+1)")
        self.assertEqual(out.provider_api_keys_masked, {
            "tavily": ["tvl****1111", "tvl****2222"],
            "exa": ["exa****3333", "exa****4444"],
        })

    def test_search_settings_update_clamps_quality_values(self):
        update = SearchSettingsUpdate(
            tavily_max_results=99,
            tavily_chunks_per_source=99,
            timeout_seconds=99,
        )

        self.assertEqual(update.tavily_max_results, 10)
        self.assertEqual(update.tavily_chunks_per_source, 5)
        self.assertEqual(update.timeout_seconds, 30)

    def test_provider_output_includes_token_budget_settings(self):
        row = AIProviderSetting(
            user_id=1,
            provider_name="openai",
            display_name="OpenAI",
            api_key="",
            base_url="https://api.openai.com/v1",
            model="gpt-4.1",
            max_context_tokens=64000,
            max_output_tokens=8192,
            enabled=True,
        )

        out = _to_out(row)

        self.assertEqual(out.max_context_tokens, 64000)
        self.assertEqual(out.max_output_tokens, 8192)

    def test_factory_passes_token_budgets_to_provider(self):
        provider = AIProviderFactory.create_provider_from_settings(
            provider_name="openai",
            api_key="sk-test",
            model="gpt-4.1",
            base_url="https://api.openai.com/v1",
            max_context_tokens=64000,
            max_output_tokens=8192,
        )

        self.assertEqual(provider.max_context_tokens, 64000)
        self.assertEqual(provider.max_output_tokens, 8192)


class SearchSettingsConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = search_settings_to_dict(None)
        for name, target, mock in (
            ("row", "get_or_create_search_settings", AsyncMock(return_value=object())),
            ("data_mock", "search_settings_to_dict", None),
            ("search", "search_web", AsyncMock(return_value=[])),
        ):
            patcher = (
                patch(f"app.routers.ai_settings.{target}", mock)
                if mock is not None
                else patch(f"app.routers.ai_settings.{target}", return_value=self.data)
            )
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    async def run_test(self, body=None):
        return await run_search_settings_test(
            body=body, db=object(), current_user=SimpleNamespace(id=7),
        )

    async def test_connection_test_uses_requested_keyless_provider_and_reports_actual_source(self):
        self.search.return_value = [WebSearchResult(
            title="Pool result", url="https://example.com/result", source_provider="parallel",
        )]

        result = await self.run_test(SearchTestRequest(provider="exa", query="Python docs"))

        settings = self.search.await_args.kwargs["settings"]
        self.assertEqual(settings.provider, "exa")
        self.assertFalse(settings.enabled)
        self.assertEqual(result.provider, "parallel")
        self.assertTrue(result.success)

    async def test_connection_test_preserves_saved_provider_without_tavily_key(self):
        self.data["provider"] = "tinyfish"

        result = await self.run_test()

        settings = self.search.await_args.kwargs["settings"]
        self.assertEqual(settings.provider, "tinyfish")
        self.assertFalse(settings.enabled)
        self.assertEqual(result.provider, "tinyfish")

    async def test_connection_test_normalizes_invalid_provider_to_auto(self):
        result = await self.run_test(SearchTestRequest(provider="unsupported"))

        self.assertEqual(self.search.await_args.kwargs["settings"].provider, "auto")
        self.assertEqual(result.provider, "auto")

    async def test_connection_test_enables_paid_tavily_without_overriding_auto_provider(self):
        await self.run_test(SearchTestRequest(tavily_api_key="tvly-test"))

        settings = self.search.await_args.kwargs["settings"]
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.tavily_api_key, "tvly-test")
        self.assertEqual(settings.provider, "auto")


if __name__ == "__main__":
    unittest.main()
