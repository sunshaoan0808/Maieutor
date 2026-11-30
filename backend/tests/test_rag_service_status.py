import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.ai.rag_service import OpenAICompatibleEmbedding, RAGService, load_rag_settings, save_rag_settings


class RAGServiceStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_retrieval_status_is_user_scoped(self):
        rag = RAGService()
        await rag.retrieve("hello", user_id=1)

        user_one = await rag.get_status(user_id=1)
        user_two = await rag.get_status(user_id=2)
        global_status = await rag.get_status()

        self.assertEqual(user_one["last_retrieval_status"]["mode"], "fallback")
        self.assertEqual(user_two["last_retrieval_status"]["mode"], "not_run")
        self.assertEqual(global_status["last_retrieval_status"]["mode"], "fallback")
        self.assertTrue(user_one["fallback_active"])

    async def test_uninitialized_status_explains_fallback(self):
        rag = RAGService()
        status = await rag.get_status(user_id=99)

        self.assertFalse(status["initialized"])
        self.assertFalse(status["embedding_enabled"])
        self.assertIn("fallback", status["message"])

    async def test_dimension_mismatch_pauses_search_and_requests_one_reset(self):
        class FakeEmbedding:
            def get_text_embedding(self, _text):
                return [0.1, 0.2]

        class DimensionMismatchCollection:
            def __init__(self):
                self.queries = 0

            def query(self, **_kwargs):
                self.queries += 1
                raise ValueError("Embedding dimension 2 does not match collection dimensionality 3")

            def count(self):
                return 3

        class EmptyCollection:
            def count(self):
                return 0

        class FakeChromaClient:
            def __init__(self):
                self.deleted = False
                self.collection = EmptyCollection()

            def delete_collection(self, name):
                self.deleted = name == "study_materials"

            def get_or_create_collection(self, **_kwargs):
                return self.collection

        rag = RAGService()
        chroma = FakeChromaClient()
        mismatched = DimensionMismatchCollection()
        rag._initialized = True
        rag._embed_model = FakeEmbedding()
        rag._collection = mismatched
        rag._chroma_client = chroma
        reset_requests = []
        rag.set_incompatibility_handler(lambda: reset_requests.append(True))

        items = await rag.retrieve("hello", user_id=7)
        again = await rag.retrieve("hello", user_id=8)
        status = await rag.get_status(user_id=7)

        # A read path must not wipe the collection every other user shares.
        self.assertEqual((items, again), ([], []))
        self.assertFalse(chroma.deleted)
        self.assertEqual(mismatched.queries, 1)
        self.assertEqual(reset_requests, [True])
        self.assertTrue(status["vector_incompatible"])
        self.assertTrue(status["fallback_active"])
        self.assertIn("重建资料索引", status["last_retrieval_status"]["message"])
        self.assertEqual(await rag.index_material(1, "t", "content", user_id=7), 0)

        # The lifecycle reset clears the collection once and resumes semantic search.
        await rag.reset_index()
        self.assertTrue(chroma.deleted)
        self.assertFalse(rag.vector_incompatible)

    async def test_vector_delete_failure_is_reported_to_recoverable_lifecycle(self):
        class BrokenCollection:
            def count(self):
                return 0

            def delete(self, **_kwargs):
                raise RuntimeError("vector delete unavailable api_key=rag-status-secret")

        rag = RAGService()
        rag._initialized = True
        rag._collection = BrokenCollection()

        with self.assertRaisesRegex(RuntimeError, "vector delete unavailable"):
            await rag.remove_material(7, user_id=3)
        self.assertIn("vector delete unavailable", rag._last_error)
        status = await rag.get_status(user_id=3)
        self.assertEqual(status["last_error_code"], "rag.operation_failed")
        self.assertRegex(status["last_error_fingerprint"], r"^[0-9a-f]{16}$")
        self.assertIn("[REDACTED]", status["last_error"])
        self.assertNotIn("rag-status-secret", status["last_error"])


class RAGSettingsPersistenceTests(unittest.TestCase):
    def test_rag_api_key_is_encrypted_at_rest_and_decrypted_on_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "rag_settings.json"
            with patch("app.ai.rag_service._get_rag_settings_path", return_value=path):
                save_rag_settings({
                    "api_key": "sk-rag-secret",
                    "base_url": "https://example.test/v1",
                    "model": "bge-m3",
                })

                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertNotEqual(raw["api_key"], "sk-rag-secret")
                self.assertTrue(raw["api_key"].startswith("enc:v1:"))

                loaded = load_rag_settings()
                self.assertEqual(loaded["api_key"], "sk-rag-secret")
                self.assertEqual(loaded["model"], "bge-m3")

    def test_auto_vectorize_defaults_true_and_persists_false(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "rag_settings.json"
            with patch("app.ai.rag_service._get_rag_settings_path", return_value=path):
                rag = RAGService()
                self.assertTrue(rag.is_auto_vectorize_enabled())

                save_rag_settings({
                    "api_key": "sk-rag-secret",
                    "base_url": "https://example.test/v1",
                    "model": "bge-m3",
                    "auto_vectorize": False,
                })
                self.assertFalse(rag.is_auto_vectorize_enabled())


class AutoVectorizeBehaviorTests(unittest.IsolatedAsyncioTestCase):
    async def test_toggling_auto_vectorize_preserves_existing_collection(self):
        class FakeCollection:
            def count(self):
                return 5

        class FakeChromaClient:
            def __init__(self):
                self.deleted = False
                self.collection = FakeCollection()

            def delete_collection(self, _name):
                self.deleted = True

            def get_or_create_collection(self, **_kwargs):
                return self.collection

        rag = RAGService()
        chroma = FakeChromaClient()
        rag._initialized = True
        rag._chroma_client = chroma
        rag._collection = chroma.collection
        rag._current_api_key = "sk-rag-secret"
        rag._current_base_url = "https://example.test/v1"
        rag._current_model = "bge-m3"
        rag._chunk_size = 512
        rag._chunk_overlap = 64

        with patch("app.ai.rag_service.validate_ai_provider_url", return_value="https://example.test/v1"):
            await rag.reinitialize(
                api_key="sk-rag-secret",
                base_url="https://example.test/v1",
                model="bge-m3",
                auto_vectorize=False,
                chunk_size=512,
                chunk_overlap=64,
            )

        self.assertFalse(rag.is_auto_vectorize_enabled())
        self.assertFalse(chroma.deleted)
        status = await rag.get_status(user_id=1)
        self.assertFalse(status["auto_vectorize"])
        self.assertEqual(status["total_chunks"], 5)

    async def test_material_service_skips_background_embedding_when_auto_vectorize_disabled(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from app.services.material_service import MaterialService

        rag = RAGService()
        rag._initialized = True
        rag._auto_vectorize = False

        service = MaterialService.__new__(MaterialService)
        service.db = SimpleNamespace(bind=None)
        service.rag = rag
        service.projections = SimpleNamespace(
            ingest=AsyncMock(return_value={"status": "degraded", "last_error": "已关闭自动向量化；SQL 关键词检索仍然可用。"})
        )
        service._embedding_available = AsyncMock(return_value=True)

        mat = SimpleNamespace(id=42, user_id=7)
        with patch("app.services.material_service.material_projection_runner.submit") as submit:
            result = await service._ingest_new_material(mat, user_id=7, sync_vectors=True)

        submit.assert_not_called()
        service.projections.ingest.assert_awaited_once_with(
            mat,
            user_id=7,
            operation="ingest",
            sync_vectors=False,
        )
        self.assertEqual(result["status"], "degraded")


class OpenAICompatibleEmbeddingTests(unittest.TestCase):
    def test_extracts_embeddings_from_standard_openai_payload(self):
        client = OpenAICompatibleEmbedding(
            api_key="test-key",
            base_url="https://example.test/v1",
            model="text-embedding-3-small",
        )

        with patch("httpx.Client.post") as post:
            post.return_value = httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [{"object": "embedding", "embedding": [0.1, 0.2, 0.3], "index": 0}],
                    "model": "text-embedding-3-small",
                },
                request=httpx.Request("POST", "https://example.test/v1/embeddings"),
            )

            embedding = client.get_text_embedding("hello")

        self.assertEqual(embedding, [0.1, 0.2, 0.3])
        self.assertEqual(post.call_args.kwargs["json"]["input"], ["hello"])

    def test_extracts_embeddings_when_relay_stringifies_json_fields(self):
        client = OpenAICompatibleEmbedding(
            api_key="test-key",
            base_url="https://relay.test/v1",
            model="text-embedding-3-small",
        )

        with patch("httpx.Client.post") as post:
            post.return_value = httpx.Response(
                200,
                json={
                    "data": '[{"embedding": "[0.4, 0.5]", "index": 0}, {"embedding": [0.6, 0.7], "index": 1}]',
                },
                request=httpx.Request("POST", "https://relay.test/v1/embeddings"),
            )

            embeddings = client.get_text_embedding_batch(["hello", "world"])

        self.assertEqual(embeddings, [[0.4, 0.5], [0.6, 0.7]])

    def test_reports_invalid_embedding_shape_as_user_readable_error(self):
        client = OpenAICompatibleEmbedding(
            api_key="test-key",
            base_url="https://example.test/v1",
            model="text-embedding-3-small",
        )

        with patch("httpx.Client.post") as post:
            post.return_value = httpx.Response(
                200,
                json={"data": "not-json"},
                request=httpx.Request("POST", "https://example.test/v1/embeddings"),
            )

            with self.assertRaisesRegex(ValueError, "Embedding 服务返回的数据格式不对"):
                client.get_text_embedding("hello")


if __name__ == "__main__":
    unittest.main()
