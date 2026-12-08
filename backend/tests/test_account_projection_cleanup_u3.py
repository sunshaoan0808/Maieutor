"""D4 external indexes: delete only one user's vectors and scoped graph nodes."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.config import settings
from app.services.account_projection_cleanup import (
    _clear_chroma_sync, _clear_neo4j, ProjectionCleanupError,
)


class ChromaProjectionErasureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": self.temp.name})
        self.patch.start()
        self.user_collection = settings.RAG_COLLECTION_NAME
        self.knowledge_collection = settings.KNOWLEDGE_CHROMA_COLLECTION_NAME

    async def asyncTearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    async def test_erases_only_target_user_from_two_real_chroma_collections(self):
        import chromadb
        root = Path(self.temp.name) / "chromadb"
        root.mkdir()
        client = chromadb.PersistentClient(path=str(root))
        for name in (self.user_collection, self.knowledge_collection):
            collection = client.get_or_create_collection(name, embedding_function=None)
            collection.add(
                ids=[f"{name}-a", f"{name}-b"],
                embeddings=[[1.0, 0.0], [0.0, 1.0]],
                documents=["A private text", "B private text"],
                metadatas=[{"user_id": "101"}, {"user_id": "202"}],
            )
        result = await asyncio.to_thread(_clear_chroma_sync, 101)
        self.assertEqual(result["remaining"], 0)
        self.assertEqual(result["deleted"], 2)
        for name in (self.user_collection, self.knowledge_collection):
            collection = client.get_collection(name)
            self.assertEqual(collection.get(where={"user_id": "101"}, include=[])["ids"], [])
            self.assertEqual(collection.get(where={"user_id": "202"}, include=[])["ids"],
                             [f"{name}-b"])

    async def test_unknown_collection_fails_closed_before_any_delete(self):
        import chromadb
        root = Path(self.temp.name) / "chromadb"
        root.mkdir()
        client = chromadb.PersistentClient(path=str(root))
        original = client.get_or_create_collection(self.user_collection, embedding_function=None)
        original.add(
            ids=["A"], embeddings=[[1.0, 0.0]],
            documents=["private"], metadatas=[{"user_id": "101"}],
        )
        client.get_or_create_collection("unknown_custom_storage")
        with self.assertRaises(ProjectionCleanupError):
            await asyncio.to_thread(_clear_chroma_sync, 101)
        self.assertEqual(original.get(include=[])["ids"], ["A"])


class Neo4jProjectionErasureTests(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_neo4j_deletion_never_deletes_unrelated_nodes(self):
        class FakeExecutor:
            def __init__(self):
                self.calls = []
                self.closed = False

            async def verify_connectivity(self):
                return

            async def execute(self, query, params):
                self.calls.append((query, dict(params)))
                return [{"n": 0}] if "RETURN count(" in query else []

            async def close(self):
                self.closed = True

        fake = FakeExecutor()
        with patch("app.services.account_projection_cleanup._neo4j_enabled", return_value=True), \
             patch("app.services.graph_store.neo4j_store.create_neo4j_executor", return_value=fake):
            result = await _clear_neo4j(7)
        self.assertEqual(result["remaining"], 0)
        self.assertTrue(fake.closed)
        self.assertEqual(len(fake.calls), 4)
        for query, params in fake.calls:
            self.assertIn("$uid", query)
            self.assertIn("$group", query)
            self.assertIn("STARTS WITH $episode_prefix", query)
            self.assertEqual(params["episode_prefix"], "mnemox-experience-7-")
            self.assertEqual(params["uid"], 7)
            self.assertNotIn("DELETE (n)", query)

    async def test_neo4j_connectivity_failure_bubbles_out(self):
        class FakeExecutor:
            async def verify_connectivity(self):
                raise OSError("mock unavailable")

            async def close(self):
                pass

        with patch("app.services.account_projection_cleanup._neo4j_enabled", return_value=True), \
             patch("app.services.graph_store.neo4j_store.create_neo4j_executor",
                   return_value=FakeExecutor()):
            with self.assertRaises(OSError):
                await _clear_neo4j(7)
