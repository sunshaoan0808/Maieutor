"""Public-SaaS per-account external Embedding egress guards.

No real provider is invoked. Disallowed users cannot be sent to model APIs
by memory worker, direct Chroma, RAG indexing, retrieval or knowledge vectors.
"""
import unittest
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.ai.rag_service import RAGService
from app.services.memory_embedding_service import (
    ChromaMemoryIndex, MemoryEmbeddingUnavailable, memory_semantic_user_allowed,
)
from app.services.memory_index_worker import MemoryIndexWorker
from app.services.memory_retrieval_service import semantic_candidates
from app.services.context_policy import ContextRequest
from app.services.rag_provider_consent import rag_embedding_user_allowed
from app.services.knowledge_embedding_service import ChromaKnowledgeEmbeddingIndex, KnowledgeEmbeddingUnavailable


class ExplodingFactory:
    def __call__(self):
        raise AssertionError("Disallowed owner triggered a SQL session")


class ProviderConsentTests(unittest.IsolatedAsyncioTestCase):
    async def test_production_memory_requires_explicit_user_id(self):
        with patch.object(settings, "ENVIRONMENT", "production"), patch.object(
            settings, "MEMORY_SEMANTIC_ALLOWED_USER_IDS", "3"
        ):
            self.assertTrue(memory_semantic_user_allowed(3))
            self.assertFalse(memory_semantic_user_allowed(2))
            self.assertFalse(memory_semantic_user_allowed(99))
            index = ChromaMemoryIndex()
            with self.assertRaises(MemoryEmbeddingUnavailable):
                await index.query(user_id=2, text="private knowledge", kinds=["memory"])
            with self.assertRaises(MemoryEmbeddingUnavailable):
                await index.upsert(2, object())
            with self.assertRaises(MemoryEmbeddingUnavailable):
                await index.metadata(2)

    async def test_background_memory_index_stops_on_empty_allowlist(self):
        class Config:
            enabled = True
        with patch.object(settings, "ENVIRONMENT", "production"), patch.object(
            settings, "MEMORY_SEMANTIC_ENABLED", True
        ), patch.object(settings, "MEMORY_SEMANTIC_ALLOWED_USER_IDS", ""), patch(
            "app.services.memory_embedding_service.get_memory_index"
        ) as idx:
            idx.return_value.configuration.return_value = Config()
            result = await MemoryIndexWorker(ExplodingFactory()).run_once()
        self.assertEqual(result["status"], "consent_required")
        self.assertEqual(result["upserts"], 0)

    async def test_memory_query_fails_closed_without_external_http(self):
        with patch.object(settings, "ENVIRONMENT", "production"), patch.object(
            settings, "MEMORY_SEMANTIC_ENABLED", True
        ), patch.object(settings, "MEMORY_SEMANTIC_ALLOWED_USER_IDS", "3"):
            result, status = await semantic_candidates(
                None, 2, ContextRequest.from_query("private learning diary"),
                kinds=("memory",),
            )
        self.assertEqual(result, [])
        self.assertEqual(status["status"], "consent_required")

    async def test_rag_owner_egress_blocked(self):
        with patch.object(settings, "ENVIRONMENT", "production"), patch.object(
            settings, "RAG_EMBEDDING_ALLOWED_USER_IDS", "3"
        ):
            self.assertTrue(rag_embedding_user_allowed(3))
            self.assertFalse(rag_embedding_user_allowed(2))
            self.assertFalse(rag_embedding_user_allowed(None))
            rag = RAGService()
            rag._initialized = True
            rag._embed_model = object()  # If gate fails, this object cannot embed.
            self.assertEqual(await rag.index_material(
                12, "private", "secret content", user_id=2), 0)
            self.assertEqual(await rag.retrieve("secret", user_id=2), [])
            self.assertEqual(rag._get_retrieval_status(2)["mode"], "fallback")

    async def test_knowledge_vectors_cannot_embed_unapproved_user(self):
        with patch.object(settings, "ENVIRONMENT", "production"), patch.object(
            settings, "RAG_EMBEDDING_ALLOWED_USER_IDS", "3"
        ):
            index = ChromaKnowledgeEmbeddingIndex()
            index._ensure_ready = AsyncMock(side_effect=AssertionError("external model started"))
            with self.assertRaises(KnowledgeEmbeddingUnavailable):
                await index.upsert(vector_key="private", text="other user text",
                                   metadata={"user_id": "2"})
            self.assertEqual(await index.query_concepts(user_id=2, text="question", top_k=5), [])
            self.assertEqual(await index.query_claims(user_id=2, text="question", top_k=5), [])
            index._ensure_ready.assert_not_awaited()

    async def test_local_fixture_mode_unchanged(self):
        with patch.object(settings, "ENVIRONMENT", "test"), patch.object(
            settings, "MEMORY_SEMANTIC_ALLOWED_USER_IDS", ""
        ), patch.object(settings, "RAG_EMBEDDING_ALLOWED_USER_IDS", ""):
            self.assertTrue(memory_semantic_user_allowed(1))
            self.assertTrue(rag_embedding_user_allowed(1))

    async def test_per_user_personal_embedding_key_is_isolated_and_self_authorized(self):
        import tempfile
        from pathlib import Path
        from app.ai.rag_service import load_rag_settings, save_rag_settings

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with patch("app.ai.rag_service.get_data_dir", return_value=tmp_path), patch.object(
                settings, "ENVIRONMENT", "production"
            ), patch.object(settings, "RAG_EMBEDDING_ALLOWED_USER_IDS", ""):
                save_rag_settings(
                    {
                        "api_key": "sk-user-101-personal",
                        "base_url": "https://api.siliconflow.cn/v1",
                        "model": "Qwen/Qwen3-Embedding-0.6B",
                    },
                    user_id=101,
                )
                self.assertEqual(load_rag_settings(user_id=101)["api_key"], "sk-user-101-personal")
                self.assertEqual(load_rag_settings(user_id=102), {})
                self.assertTrue(rag_embedding_user_allowed(101))
                self.assertFalse(rag_embedding_user_allowed(102))
