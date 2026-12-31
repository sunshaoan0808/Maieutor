"""SiliconFlow-compatible rerank contract. All requests use an in-memory HTTP mock."""
import math
import unittest
from dataclasses import dataclass
from unittest.mock import patch

import httpx

from app.config import settings
from app.services.rag_rerank_service import (
    SUPPORTED_MODELS,
    allow_rerank_user,
    parse_rerank_indices,
    rerank_owned_hits,
    valid_provider_base_url,
)


@dataclass(frozen=True)
class Hit:
    title: str
    excerpt: str
    source_id: int


class RerankContractTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.candidates = [
            Hit("Python", "int('abc') raises ValueError", 1),
            Hit("Agent", "The runtime executes tool calls", 2),
            Hit("RAG", "ABC-200 is not ABC-20", 3),
            Hit("Coaching", "An independent failed retest needs evidence", 4),
        ]
        self.seen = []

    def mock_http(self, payload, *, code=200):
        def handler(request):
            self.seen.append(request)
            return httpx.Response(code, json=payload)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5)

    async def invoke(self, payload, *, user_id=3, query="ABC-200", code=200, enabled=True, key="mock-key"):
        config = {
            "api_key": key,
            "base_url": "https://api.siliconflow.cn/v1",
            "reranker_model": "Qwen/Qwen3-Reranker-0.6B",
        }
        with patch.object(settings, "RETRIEVAL_RERANK_ENABLED", enabled), patch.object(
            settings, "RETRIEVAL_RERANK_ALLOWED_USER_IDS", "3"
        ), patch("app.services.rag_rerank_service.load_rag_settings", return_value=config):
            async with self.mock_http(payload, code=code) as client:
                output, status = await rerank_owned_hits(
                    query, list(self.candidates), user_id=user_id, http_client=client,
                )
        return output, status

    async def test_valid_provider_url_allows_only_siliconflow(self):
        self.assertEqual(valid_provider_base_url("https://api.siliconflow.cn/v1"), "https://api.siliconflow.cn/v1")
        for address in (
            "http://api.siliconflow.cn/v1", "https://127.0.0.1/v1",
            "https://api.siliconflow.cn.attacker.test/v1",
            "https://api.siliconflow.cn@evil.test/v1",
            "https://api.siliconflow.cn/v1?url=http://localhost",
            "https://api.siliconflow.cn:8080/v1",
        ):
            with self.subTest(url=address):
                self.assertIsNone(valid_provider_base_url(address))

    async def test_consent_gate_refuses_all_by_default(self):
        with patch.object(settings, "RETRIEVAL_RERANK_ENABLED", False), patch.object(
            settings, "RETRIEVAL_RERANK_ALLOWED_USER_IDS", "3"
        ):
            self.assertFalse(allow_rerank_user(3))
        result, status = await self.invoke({}, user_id=4)
        self.assertEqual(status, "disabled")
        self.assertEqual(result, self.candidates)
        self.assertFalse(self.seen)

    async def test_valid_order_is_only_permutation_of_owned_candidates(self):
        payload = {"results": [
            {"index": 2, "relevance_score": 0.99},
            {"index": 0, "relevance_score": 0.7},
        ]}
        result, status = await self.invoke(payload)
        self.assertEqual(status, "ok")
        self.assertEqual([h.source_id for h in result], [3, 1, 2, 4])
        self.assertEqual({id(h) for h in result}, {id(h) for h in self.candidates})
        request = self.seen[0]
        self.assertEqual(str(request.url), "https://api.siliconflow.cn/v1/rerank")
        self.assertEqual(request.headers["Authorization"], "Bearer mock-key")
        self.assertIs(__import__("json").loads(request.content)["return_documents"], False)

    async def test_provider_failure_keeps_original_order(self):
        for status_code in (400, 401, 429, 500, 503):
            with self.subTest(status_code=status_code):
                result, status = await self.invoke({"message": "provider unavailable"}, code=status_code)
                self.assertEqual(status, "degraded")
                self.assertEqual(result, self.candidates)

    async def test_invalid_provider_response_never_adds_new_data(self):
        invalid_payloads = (
            {}, {"results": []},
            {"results": [{"index": 400, "relevance_score": 0.9}]},
            {"results": [{"index": -1, "relevance_score": 0.9}]},
            {"results": [{"index": True, "relevance_score": 0.9}]},
            {"results": [{"index": 0, "relevance_score": float("nan")}]},
            {"results": [{"index": 0, "relevance_score": 0.5}, {"index": 0, "relevance_score": 0.4}]},
            {"results": ["not a document"]},
        )
        for payload in invalid_payloads:
            with self.subTest(payload=str(payload)[:70]):
                result, status = await self.invoke(payload)
                self.assertEqual(status, "degraded")
                self.assertEqual(result, self.candidates)

    async def test_unconfigured_key_skips_external_call(self):
        result, status = await self.invoke({}, key="")
        self.assertEqual(status, "unconfigured")
        self.assertEqual(result, self.candidates)
        self.assertFalse(self.seen)

    async def test_query_and_document_size_are_capped(self):
        payload = {"results": [{"index": 0, "relevance_score": 0.8}]}
        with patch.object(settings, "RETRIEVAL_RERANK_ENABLED", True), patch.object(
            settings, "RETRIEVAL_RERANK_ALLOWED_USER_IDS", "3"
        ), patch("app.services.rag_rerank_service.load_rag_settings", return_value={
            "api_key": "mock-key", "base_url": "https://api.siliconflow.cn/v1",
            "reranker_model": "Qwen/Qwen3-Reranker-0.6B",
        }):
            many = [Hit("QA", "private-doc-" + "a" * 5000, i) for i in range(60)]
            async with self.mock_http(payload) as client:
                output, status = await rerank_owned_hits("q" * 2000, many, user_id=3, http_client=client)
        self.assertEqual(status, "ok")
        self.assertEqual(len(output), 60)
        payload = __import__("json").loads(self.seen[0].content)
        self.assertEqual(len(payload["query"]), 500)
        self.assertEqual(len(payload["documents"]), 18)
        self.assertTrue(all(len(doc) <= 1000 for doc in payload["documents"]))
        self.assertEqual([x.source_id for x in output], list(range(60)))

    async def test_baseline_models_are_supported(self):
        self.assertIn("BAAI/bge-reranker-v2-m3", SUPPORTED_MODELS)
        self.assertIn("Qwen/Qwen3-Reranker-0.6B", SUPPORTED_MODELS)

    async def test_rerank_reads_per_user_rag_settings(self):
        payload = {"results": [{"index": 0, "relevance_score": 0.9}]}
        with patch.object(settings, "RETRIEVAL_RERANK_ENABLED", True), patch.object(
            settings, "RETRIEVAL_RERANK_ALLOWED_USER_IDS", "7"
        ), patch("app.services.rag_rerank_service.load_rag_settings", return_value={
            "api_key": "user-7-key",
            "base_url": "https://api.siliconflow.cn/v1",
            "reranker_model": "Qwen/Qwen3-Reranker-0.6B",
        }) as mock_load:
            async with self.mock_http(payload) as client:
                _, status = await rerank_owned_hits("ABC-200", list(self.candidates), user_id=7, http_client=client)
        self.assertEqual(status, "ok")
        mock_load.assert_called_once_with(user_id=7)
