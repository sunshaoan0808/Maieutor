import unittest
from unittest.mock import patch

from app.ai.emrank_backup import (
    is_retryable_embedding_error,
    metadata_matches_identity,
    resolve_emrank_collection_name,
    select_embedding_route,
)
from app.ai.rag_service import RAGService


class EMRankBackupIdentityTests(unittest.TestCase):
    def test_user_collection_identity_is_versioned_and_cannot_share_global_index(self):
        rag = RAGService()

        identity = rag.get_collection_identity(user_id=42, model="emrank-embed", dimension=1024)

        self.assertEqual(identity["name"], "study_materials_v2_u42_d1024")
        self.assertEqual(identity["user_id"], 42)
        self.assertEqual(identity["dimension"], 1024)
        self.assertNotEqual(identity["name"], "study_materials")

    def test_dimension_gate_refuses_unknown_or_mismatched_vectors(self):
        rag = RAGService()
        rag._expected_embedding_dimension = 1024

        self.assertTrue(rag.embedding_dimension_allowed([0.0] * 1024))
        self.assertFalse(rag.embedding_dimension_allowed([0.0] * 1536))
        self.assertFalse(rag.embedding_dimension_allowed([0.0] * 1023))
        self.assertFalse(rag.embedding_dimension_allowed([]))

    def test_identity_helpers_refuse_metadata_from_another_user_or_model(self):
        self.assertEqual(
            resolve_emrank_collection_name(
                base_name="study_materials", user_id=42, model="emrank-embed", dimension=1024
            ),
            "study_materials_v2_u42_d1024",
        )
        metadata = {
            "embedding_provider": "emrank",
            "embedding_model": "emrank-embed",
            "embedding_dimension": 1024,
            "collection_version": "v2",
            "user_id": 42,
        }
        self.assertTrue(metadata_matches_identity(metadata, user_id=42, model="emrank-embed", dimension=1024))
        self.assertFalse(metadata_matches_identity(metadata, user_id=43, model="emrank-embed", dimension=1024))
        self.assertFalse(metadata_matches_identity(metadata, user_id=42, model="other", dimension=1024))
        self.assertFalse(metadata_matches_identity(metadata, user_id=42, model="emrank-embed", dimension=1536))

    def test_identity_builder_refuses_missing_dimension_instead_of_using_global_collection(self):
        with self.assertRaises(ValueError):
            resolve_emrank_collection_name(
                base_name="study_materials", user_id=42, model="emrank-embed", dimension=0
            )
        with self.assertRaises(ValueError):
            resolve_emrank_collection_name(
                base_name="study_materials", user_id=42, model="emrank-embed", dimension=-1
            )

    def test_emrank_backup_is_disabled_without_explicit_dimension(self):
        with patch("app.ai.rag_service.settings.RAG_EMRANK_ENABLED", True), patch(
            "app.ai.rag_service.settings.RAG_EMRANK_EMBEDDING_DIMENSION", 0
        ):
            rag = RAGService()
            self.assertIsNone(rag.get_emrank_backup_config())

    def test_only_transient_provider_errors_are_retryable(self):
        self.assertTrue(is_retryable_embedding_error(ValueError("Embedding 服务请求失败 (503): unavailable")))
        self.assertTrue(is_retryable_embedding_error(TimeoutError("timed out")))
        self.assertTrue(is_retryable_embedding_error(ValueError("429 too many requests")))
        self.assertFalse(is_retryable_embedding_error(ValueError("invalid input")))
        self.assertFalse(is_retryable_embedding_error(ValueError("dimension mismatch")))

    def test_route_keeps_primary_until_failure_then_selects_complete_backup(self):
        primary = {
            "api_key": "primary-key",
            "base_url": "https://primary.example/v1",
            "model": "primary-model",
            "dimension": 1536,
            "collection_name": "study_materials_u42",
        }
        backup = {
            "api_key": "emrank-key",
            "base_url": "https://emrank.example/v1",
            "model": "bge-m3",
            "dimension": 1024,
            "collection_name": "study_materials_v2_u42_d1024",
        }

        selected_primary = select_embedding_route(primary=primary, backup=backup, primary_failed=False)
        self.assertIsNotNone(selected_primary)
        self.assertEqual(selected_primary["model"], "primary-model")
        selected = select_embedding_route(primary=primary, backup=backup, primary_failed=True)
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected["model"], "bge-m3")
        self.assertTrue(selected["is_backup"])
        self.assertEqual(selected["dimension"], 1024)

    def test_route_refuses_incomplete_backup_after_primary_failure(self):
        primary = {"api_key": "primary-key", "model": "primary-model", "dimension": 1536}
        self.assertIsNone(select_embedding_route(primary=primary, backup={"model": "bge-m3", "dimension": 1024}, primary_failed=True))

    def test_emrank_backup_config_uses_versioned_user_identity(self):
        with patch("app.ai.rag_service.settings.RAG_EMRANK_ENABLED", True), patch(
            "app.ai.rag_service.settings.RAG_EMRANK_EMBEDDING_DIMENSION", 1024
        ), patch("app.ai.rag_service.settings.RAG_EMRANK_API_KEY", "emrank-key"), patch(
            "app.ai.rag_service.settings.RAG_EMRANK_BASE_URL", "https://emrank.example/v1"
        ), patch("app.ai.rag_service.settings.RAG_EMRANK_MODEL", "emrank-embed"):
            rag = RAGService()
            config = rag.get_emrank_backup_config(user_id=42)

        self.assertEqual(config["dimension"], 1024)
        self.assertEqual(config["collection_name"], "study_materials_v2_u42_d1024")
        self.assertEqual(config["api_key"], "emrank-key")

    def test_emrank_backup_can_read_secret_from_environment_without_persisting_it(self):
        with patch("app.ai.rag_service.settings.RAG_EMRANK_ENABLED", True), patch.dict(
            "os.environ",
            {
                "EMRANK_API_KEY": "environment-secret",
                "EMRANK_BASE_URL": "https://emrank.example/v1",
                "EMRANK_EMBEDDING_MODEL": "BAAI/bge-m3",
                "EMRANK_EMBEDDING_DIMENSION": "1024",
            },
            clear=False,
        ), patch("app.ai.rag_service.settings.RAG_EMRANK_API_KEY", ""), patch(
            "app.ai.rag_service.settings.RAG_EMRANK_BASE_URL", ""
        ), patch("app.ai.rag_service.settings.RAG_EMRANK_MODEL", ""), patch(
            "app.ai.rag_service.settings.RAG_EMRANK_EMBEDDING_DIMENSION", 0
        ):
            config = RAGService().get_emrank_backup_config(user_id=42)

        self.assertIsNotNone(config)
        assert config is not None
        self.assertEqual(config["api_key"], "environment-secret")
        self.assertEqual(config["dimension"], 1024)


class EMRankBackupIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_retrieve_refuses_dimension_mismatch_before_query(self):
        class FakeEmbedding:
            def get_text_embedding(self, _text):
                return [0.1] * 1023

        class Collection:
            def query(self, **_kwargs):
                raise AssertionError("dimension gate must run before Chroma query")

        rag = RAGService()
        rag._initialized = True
        rag._embed_model = FakeEmbedding()
        rag._collection = Collection()
        rag._expected_embedding_dimension = 1024

        with patch("app.services.rag_provider_consent.rag_embedding_user_allowed", return_value=True):
            result = await rag.retrieve("hello")

        self.assertEqual(result, [])
        self.assertTrue(rag.vector_incompatible)
        self.assertEqual(rag._last_retrieval_status["mode"], "fallback")

    async def test_primary_failure_indexes_into_separate_emrank_collection(self):
        class Collection:
            def __init__(self):
                self.added = []

            def delete(self, **_kwargs):
                return None

            def add(self, **kwargs):
                self.added.append(kwargs)

        class Primary:
            def __init__(self):
                self.calls = 0

            def get_text_embedding_batch(self, _texts):
                self.calls += 1
                raise ValueError("Embedding 服务请求失败 (503): unavailable")

        class Backup:
            def __init__(self):
                self.calls = 0

            def get_text_embedding_batch(self, texts):
                self.calls += 1
                return [[0.1, 0.2] for _ in texts]

        primary_collection = Collection()
        backup_collection = Collection()
        primary = Primary()
        backup = Backup()
        rag = RAGService()
        rag._user_runtimes[7] = {
            "collection": primary_collection,
            "embed_model": primary,
            "primary_embed_model": primary,
            "backup_embed_model": backup,
            "backup_collection": backup_collection,
            "backup_collection_name": "study_materials_v2_u7_d2",
            "backup_dimension": 2,
            "splitter": None,
            "chunk_size": 512,
            "chunk_overlap": 64,
            "embedding_enabled": True,
            "vector_incompatible": False,
            "last_error": "",
        }

        with patch("app.services.rag_provider_consent.rag_embedding_user_allowed", return_value=True):
            count = await rag.index_material(7, "title", "content", user_id=7)

        self.assertEqual(count, 1)
        self.assertEqual(primary.calls, 1)
        self.assertEqual(backup.calls, 1)
        self.assertEqual(primary_collection.added, [])
        self.assertEqual(len(backup_collection.added), 1)
        self.assertEqual(backup_collection.added[0]["embeddings"], [[0.1, 0.2]])
        self.assertEqual(rag._last_retrieval_status["mode"], "backup")

    async def test_backup_dimension_mismatch_is_refused_before_collection_write(self):
        class Collection:
            def __init__(self):
                self.added = []

            def delete(self, **_kwargs):
                return None

            def add(self, **kwargs):
                self.added.append(kwargs)

        class Primary:
            def get_text_embedding_batch(self, _texts):
                raise ValueError("Embedding 服务请求失败 (503): unavailable")

        class Backup:
            def get_text_embedding_batch(self, texts):
                return [[0.1, 0.2, 0.3] for _ in texts]

        backup_collection = Collection()
        rag = RAGService()
        rag._user_runtimes[7] = {
            "collection": Collection(),
            "embed_model": Primary(),
            "primary_embed_model": Primary(),
            "backup_embed_model": Backup(),
            "backup_collection": backup_collection,
            "backup_collection_name": "study_materials_v2_u7_d2",
            "backup_dimension": 2,
            "splitter": None,
            "chunk_size": 512,
            "chunk_overlap": 64,
            "embedding_enabled": True,
            "vector_incompatible": False,
            "last_error": "",
        }

        with patch("app.services.rag_provider_consent.rag_embedding_user_allowed", return_value=True):
            count = await rag.index_material(8, "title", "content", user_id=7)

        self.assertEqual(count, 0)
        self.assertEqual(backup_collection.added, [])
        self.assertIn("维度", rag._user_runtimes[7]["last_error"])

    async def test_primary_query_failure_reads_the_separate_backup_collection(self):
        class Collection:
            def __init__(self, rows=None):
                self.rows = rows or []

            def delete(self, **_kwargs):
                return None

            def count(self):
                return len(self.rows)

            def query(self, **_kwargs):
                return {
                    "documents": [["backup text"]],
                    "metadatas": [[{"material_id": "7", "title": "title", "chunk_index": 0}]],
                    "distances": [[0.2]],
                }

        class Primary:
            def get_text_embedding(self, _query):
                raise ValueError("Embedding 服务请求失败 (503): unavailable")

        class Backup:
            def get_text_embedding(self, _query):
                return [0.1, 0.2]

        rag = RAGService()
        rag._user_runtimes[7] = {
            "collection": Collection(),
            "embed_model": Primary(),
            "primary_embed_model": Primary(),
            "backup_embed_model": Backup(),
            "backup_collection": Collection(["existing"]),
            "backup_collection_name": "study_materials_v2_u7_d2",
            "backup_dimension": 2,
            "top_k": 5,
            "similarity_threshold": 0.3,
            "embedding_enabled": True,
            "vector_incompatible": False,
            "last_error": "",
        }

        with patch("app.services.rag_provider_consent.rag_embedding_user_allowed", return_value=True):
            result = await rag.retrieve("hello", user_id=7)

        self.assertEqual(result[0]["text"], "backup text")
        self.assertEqual(rag._last_retrieval_status["mode"], "backup")


if __name__ == "__main__":
    unittest.main()
