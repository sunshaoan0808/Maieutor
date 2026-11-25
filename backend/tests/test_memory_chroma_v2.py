import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class MemoryChromaIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_index_filters_tenants_and_erasure_covers_model_versions(self):
        import os
        from types import SimpleNamespace
        import chromadb
        from app.services.memory_embedding_service import ChromaMemoryIndex
        from app.services.memory_source_service import MemoryDocument
        from app.services.account_projection_cleanup import _clear_chroma_sync

        class Embedder:
            calls = 0
            def get_text_embedding(self, text):
                self.calls += 1
                return [1.0, 0.0, 0.0]

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"MNEMOX_DATA_DIR": directory}):
            root = Path(directory) / "chromadb"
            client = chromadb.PersistentClient(path=str(root))
            name = "maieutor_memory_" + "a" * 20
            collection = client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
            index = ChromaMemoryIndex()
            index._collection = collection
            index._client = client
            index._model = Embedder()
            index._fingerprint = "test"
            config = SimpleNamespace(enabled=True, fingerprint="test")
            document = MemoryDocument.create("memory:1", "memory", "short explanations", {"value": "short"})
            with patch.object(index, "configuration", return_value=config):
                await index.upsert(1, document)
                await index.upsert(2, document)
                hits = await index.query(user_id=1, text="concise", kinds=("memory",), limit=5)
                self.assertEqual(len(hits), 1)
                self.assertEqual(hits[0]["source_version"], document.version)
                self.assertEqual(set(await index.metadata(1)), {"1:memory:1"})
                count = index._model.calls
                await index.query(user_id=1, text="concise", kinds=("raw",), limit=5)
                self.assertEqual(index._model.calls, count)  # Same query embedding, not cached source text.
                updated = MemoryDocument.create("memory:1", "memory", "new preference", {"value": "new"})
                await index.upsert(1, updated)
                await index.delete_version(1, document, name)
                self.assertEqual((await index.metadata(1))["1:memory:1"]["source_version"], updated.version)
            old = client.get_or_create_collection("maieutor_memory_" + "b" * 20)
            old.upsert(ids=["old-a", "old-b"], embeddings=[[1., 0., 0.], [1., 0., 0.]],
                       metadatas=[{"user_id": "1"}, {"user_id": "2"}])
            result = await asyncio.to_thread(_clear_chroma_sync, 1)
            self.assertEqual(result["deleted"], 2)
            self.assertFalse(collection.get(where={"user_id": "1"}, include=[])["ids"])
            self.assertEqual(collection.get(where={"user_id": "2"}, include=[])["ids"], ["2:memory:1"])
            self.assertEqual(old.get(where={"user_id": "2"}, include=[])["ids"], ["old-b"])
