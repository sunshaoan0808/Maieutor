"""Optional, rebuildable Chroma memory projection, isolated from knowledge/materials.

Only source IDs and versions are returned by search. SQL supplies all answer text.
"""
from __future__ import annotations

import asyncio
from dataclasses import replace
import hashlib
import json
from typing import Any

from app.config import settings


class MemoryEmbeddingUnavailable(RuntimeError):
    pass


def memory_semantic_user_allowed(user_id: int) -> bool:
    """External memory Embedding requires explicit per-user allowlist in public deployments."""
    if str(settings.ENVIRONMENT).lower() not in {"prod", "production"}:
        return True
    allowed = {value.strip() for value in str(settings.MEMORY_SEMANTIC_ALLOWED_USER_IDS).split(",")
               if value.strip().isdigit()}
    return str(int(user_id)) in allowed


class ChromaMemoryIndex:
    def __init__(self):
        self._client = None
        self._collection = None
        self._model = None
        self._fingerprint = ""
        self._credential_hash = None
        self._ready_lock = asyncio.Lock()
        self._query_vectors = {}
        self._vector_lock = asyncio.Lock()

    def configuration(self):
        from app.services.knowledge_embedding_service import knowledge_embedding_configuration
        config = knowledge_embedding_configuration()
        from app.ai.rag_service import load_rag_settings
        saved = load_rag_settings()
        enabled = bool(settings.MEMORY_SEMANTIC_ENABLED and
                       (saved.get("api_key") or settings.OPENAI_API_KEY) and config.embedding_model)
        return replace(config, collection=f"maieutor_memory_{config.fingerprint[:20]}", enabled=enabled)

    async def _ready(self):
        config = self.configuration()
        if not config.enabled:
            raise MemoryEmbeddingUnavailable("memory_embedding_not_configured")
        async with self._ready_lock:
            from app.ai.rag_service import load_rag_settings
            saved = load_rag_settings()
            api_key = str(saved.get("api_key") or settings.OPENAI_API_KEY or "")
            credential_hash = hashlib.sha256(api_key.encode()).hexdigest()
            if (self._fingerprint == config.fingerprint and self._collection is not None
                    and self._credential_hash in (None, credential_hash)):
                self._credential_hash = credential_hash
                return config
            from app.ai.rag_service import create_embedding_model, load_rag_settings
            from app.utils.outbound_url import validate_ai_provider_url
            from app.utils.paths import get_chromadb_dir
            base_url = await validate_ai_provider_url(config.base_url)
            saved = load_rag_settings()
            api_key = str(saved.get("api_key") or settings.OPENAI_API_KEY or "")

            def initialize():
                import chromadb
                client = chromadb.PersistentClient(path=str(get_chromadb_dir()))
                collection = client.get_or_create_collection(
                    name=config.collection, metadata={"hnsw:space": "cosine", "purpose": "maieutor_memory"})
                model = create_embedding_model(api_key=api_key, base_url=base_url,
                                               model=config.embedding_model)
                return client, collection, model

            self._client, self._collection, self._model = await asyncio.to_thread(initialize)
            self._fingerprint = config.fingerprint
            self._credential_hash = credential_hash
            self._query_vectors.clear()
        return config

    async def _query_vector(self, user_id, text):
        # Cache embeddings only, never source eligibility or result text.
        # Tenant and provider fingerprint are part of the key.
        key = (self._fingerprint, int(user_id), hashlib.sha256(text.encode()).hexdigest())
        async with self._vector_lock:
            if key not in self._query_vectors:
                vector = await asyncio.to_thread(self._model.get_text_embedding, text)
                if len(self._query_vectors) >= 64:
                    self._query_vectors.pop(next(iter(self._query_vectors)))
                self._query_vectors[key] = vector
            return self._query_vectors[key]

    async def query(self, *, user_id, text, kinds, limit=30):
        if not memory_semantic_user_allowed(user_id):
            raise MemoryEmbeddingUnavailable("memory_provider_consent_required")
        async def run():
            await self._ready()
            collection = self._collection
            vector = await self._query_vector(user_id, str(text)[:2000])
            filters = {"$and": [{"user_id": str(int(user_id))}, {"kind": {"$in": list(kinds)}}]}
            result = await asyncio.to_thread(collection.query, query_embeddings=[vector],
                n_results=max(1, min(int(limit), 60)), where=filters,
                include=["metadatas", "distances"])
            hits = []
            for meta, distance in zip((result.get("metadatas") or [[]])[0],
                                      (result.get("distances") or [[]])[0]):
                if not isinstance(meta, dict) or meta.get("user_id") != str(user_id):
                    continue
                score = 1.0 - float(distance) / 2.0
                if score >= settings.MEMORY_SEMANTIC_MIN_SCORE:
                    hits.append({"source": meta.get("source"),
                                 "source_version": meta.get("source_version"), "score": score})
            return hits
        return await asyncio.wait_for(run(), timeout=settings.MEMORY_RETRIEVAL_TIMEOUT_SECONDS)

    async def metadata(self, user_id):
        if not memory_semantic_user_allowed(user_id):
            raise MemoryEmbeddingUnavailable("memory_provider_consent_required")
        await self._ready()
        collection = self._collection
        result = {}
        offset = 0
        while True:
            page = await asyncio.to_thread(collection.get, where={"user_id": str(user_id)},
                                           include=["metadatas"], limit=500, offset=offset)
            ids = page.get("ids") or []
            for key, meta in zip(ids, page.get("metadatas") or []):
                result[key] = meta or {}
            if len(ids) < 500:
                return result
            offset += len(ids)

    async def upsert(self, user_id, document):
        if not memory_semantic_user_allowed(user_id):
            raise MemoryEmbeddingUnavailable("memory_provider_consent_required")
        async def run():
            await self._ready()
            collection, model = self._collection, self._model
            vector = await asyncio.to_thread(model.get_text_embedding,
                                             document.text[:settings.MEMORY_INDEX_MAX_SOURCE_CHARS])
            await asyncio.to_thread(collection.upsert, ids=[f"{user_id}:{document.source}"],
                embeddings=[vector], metadatas=[document.metadata(user_id)])
            return collection.name
        return await asyncio.wait_for(run(), timeout=settings.MEMORY_INDEX_TIMEOUT_SECONDS)

    async def delete_version(self, user_id, document, collection=None):
        if self._client is None:
            await self._ready()
        target = self._client.get_collection(collection) if collection else self._collection
        await asyncio.to_thread(target.delete, ids=[f"{user_id}:{document.source}"],
                                where={"source_version": document.version})

    async def purge_user(self, user_id):
        # Does not require provider credentials or call the embedding model.
        import re
        from app.utils.paths import get_chromadb_dir
        def purge():
            import chromadb
            client = self._client or chromadb.PersistentClient(path=str(get_chromadb_dir()))
            for item in client.list_collections():
                name = item if isinstance(item, str) else item.name
                if re.fullmatch(r"maieutor_memory_[0-9a-f]{20}", name):
                    client.get_collection(name).delete(where={"user_id": str(user_id)})
        await asyncio.to_thread(purge)

    async def delete_ids(self, keys):
        if keys:
            await self._ready()
            await asyncio.to_thread(self._collection.delete, ids=list(keys))


_memory_index = None


def get_memory_index():
    global _memory_index
    if _memory_index is None:
        _memory_index = ChromaMemoryIndex()
    return _memory_index
