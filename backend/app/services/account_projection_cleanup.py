"""Idempotent user projection erasure, independently verified per backend."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from app.config import settings
from app.utils.paths import get_chromadb_dir


class ProjectionCleanupError(RuntimeError):
    pass


def _clear_chroma_sync(user_id: int) -> dict:
    root = get_chromadb_dir()
    if not root.exists():
        return {"backend": "chroma", "present": False, "remaining": 0}
    if root.is_symlink():
        raise ProjectionCleanupError("linked_chroma_storage")
    import chromadb
    client = chromadb.PersistentClient(path=str(root))
    allowed = {settings.RAG_COLLECTION_NAME, settings.KNOWLEDGE_CHROMA_COLLECTION_NAME}
    collections = client.list_collections()
    names = [item if isinstance(item, str) else item.name for item in collections]
    # All provider-versioned memory collections must be erased even when
    # semantic retrieval is currently disabled or its model has changed.
    memory_names = {name for name in names if re.fullmatch(r"maieutor_memory_[0-9a-f]{20}", name)}
    allowed.update(memory_names)
    unexpected = set(names) - allowed
    if unexpected:
        raise ProjectionCleanupError("unknown_chroma_collection")
    deleted = 0
    for name in names:
        collection = client.get_collection(name)
        for uid in (str(user_id), int(user_id)):
            for _ in range(100000):
                ids = collection.get(where={"user_id": uid}, limit=500, include=[])["ids"]
                if not ids:
                    break
                collection.delete(ids=ids)
                deleted += len(ids)
            if collection.get(where={"user_id": uid}, limit=1, include=[])["ids"]:
                raise ProjectionCleanupError("chroma_delete_not_verified")
    return {"backend": "chroma", "present": True, "deleted": deleted, "remaining": 0}


def _neo4j_enabled() -> bool:
    return bool(
        settings.GRAPH_BACKEND == "neo4j"
        or settings.NEO4J_GRAPH_ENABLED or settings.NEO4J_GRAPH_SHADOW
        or settings.GRAPHITI_ENABLED or settings.GRAPHITI_SHADOW
        or settings.GRAPHITI_EPISODES_ENABLED
    )


async def _clear_neo4j(user_id: int) -> dict:
    if not _neo4j_enabled():
        return {"backend": "neo4j", "enabled": False, "remaining": 0}
    from app.services.graph_store.neo4j_store import create_neo4j_executor
    from app.services.graphiti_shadow_service import graphiti_group_id
    client = create_neo4j_executor()
    try:
        await client.verify_connectivity()
        params = {
            "uid": int(user_id),
            "group": graphiti_group_id(user_id),
            # Graphiti V2 episodes are source-version groups, not the shared
            # deterministic temporal group. Every group starts with a fixed
            # user-specific prefix: mnemox-experience-<uid>-<id>-<uuid>.
            "episode_prefix": f"mnemox-experience-{int(user_id)}-",
        }
        # Literal user ID and group prefix are query parameters, not string
        # interpolation. Exact prefix includes a trailing hyphen to avoid
        # matching user 7 when deleting user 70.
        clause = "(r.user_id=$uid OR r.group_id=$group OR r.group_id STARTS WITH $episode_prefix)"
        await client.execute(f"MATCH ()-[r]-() WHERE {clause} DELETE r", params)
        node_clause = "(n.user_id=$uid OR n.group_id=$group OR n.group_id STARTS WITH $episode_prefix)"
        await client.execute(f"MATCH (n) WHERE {node_clause} DETACH DELETE n", params)
        edge = await client.execute(
            f"MATCH ()-[r]-() WHERE {clause} RETURN count(r) AS n", params
        )
        node = await client.execute(
            f"MATCH (n) WHERE {node_clause} RETURN count(n) AS n", params
        )
        remaining = int(edge[0]["n"] if edge else 0) + int(node[0]["n"] if node else 0)
        if remaining:
            raise ProjectionCleanupError("neo4j_delete_not_verified")
        return {"backend": "neo4j", "enabled": True, "remaining": 0}
    finally:
        await client.close()


async def clear_user_projections(user_id: int) -> dict:
    """Raise on any enabled backend that cannot be deleted and verified."""
    try:
        chroma = await asyncio.to_thread(_clear_chroma_sync, int(user_id))
        graph = await _clear_neo4j(int(user_id))
    except Exception as exc:
        raise ProjectionCleanupError(type(exc).__name__) from exc
    return {"chroma": chroma, "neo4j": graph}


async def verify_user_projections_empty(user_id: int) -> None:
    # Both operations are safe to repeat and verify zero owned objects.
    await clear_user_projections(user_id)
