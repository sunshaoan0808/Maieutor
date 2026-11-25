"""Run inside an isolated Mnemox image with a tmpfs data directory, key on stdin.

This exercises the actual Chroma memory index and rerank adapter without a
production DB, production volume or user content. Makes at most five requests.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.ai.rag_service import load_rag_settings, save_rag_settings
from app.config import settings
from app.services.memory_embedding_service import ChromaMemoryIndex, MemoryEmbeddingUnavailable
from app.services.memory_source_service import MemoryDocument
from app.services.rag_provider_consent import rag_embedding_user_allowed
from app.services.rag_rerank_service import rerank_owned_hits
from app.utils.paths import get_data_dir

OWNER, OTHER = 900001, 900002
BASE = "https://api.siliconflow.cn/v1"
EMBED = "Qwen/Qwen3-Embedding-0.6B"
RERANK = ("Qwen/Qwen3-Reranker-0.6B", "BAAI/bge-reranker-v2-m3")
QUERY = "甲用户请求乙用户的资料如何安全过滤？"
GOLD = "SQL 多用户隔离：查询必须通过 user_id 和实体所有权条件进行权限过滤。"
DISTRACTOR = "用户记忆中待确认候选不可直接当已确认事实投入正式教学提示。"


async def run():
    assert settings.ENVIRONMENT == "production"
    root = get_data_dir()
    assert root == Path("/mnemox-live-qa") and not any(root.iterdir()), "isolated tmpfs required"
    assert rag_embedding_user_allowed(OWNER) and not rag_embedding_user_allowed(OTHER)
    key = sys.stdin.read().strip()
    assert key.startswith("sk-")
    cfg = {"api_key": key, "base_url": BASE, "model": EMBED, "reranker_model": RERANK[0]}
    os.umask(0o077)
    save_rag_settings(cfg)
    assert load_rag_settings() == cfg
    stored = json.loads((root / "rag_settings.json").read_bytes())
    assert stored["api_key"].startswith("enc:v1:") and key != stored["api_key"]

    requests = []
    sync_send, async_send = httpx.Client.send, httpx.AsyncClient.send

    def count(request):
        assert (request.url.scheme, request.url.host) == ("https", "api.siliconflow.cn")
        assert request.url.path in {"/v1/embeddings", "/v1/rerank"} and len(requests) < 5
        requests.append(request.url.path.rsplit("/", 1)[-1])

    def guarded_sync(client, request, *args, **kwargs):
        count(request)
        return sync_send(client, request, *args, **kwargs)

    async def guarded_async(client, request, *args, **kwargs):
        count(request)
        return await async_send(client, request, *args, **kwargs)

    with patch.object(httpx.Client, "send", guarded_sync), patch.object(httpx.AsyncClient, "send", guarded_async):
        index = ChromaMemoryIndex()
        for i, text in enumerate((DISTRACTOR, GOLD)):
            document = MemoryDocument.create(f"memory:{i + 1}", "memory", text, {"text": text})
            await index.upsert(OWNER, document)
        hits = await index.query(user_id=OWNER, text=QUERY, kinds=["memory"])
        assert any(hit["source"] == "memory:2" for hit in hits)
        vectors = index._collection.get(include=["embeddings"])["embeddings"]
        assert len(vectors) == 2 and all(len(vector) == 1024 for vector in vectors)
        try:
            await index.query(user_id=OTHER, text=QUERY, kinds=["memory"])
        except MemoryEmbeddingUnavailable as exc:
            assert str(exc) == "memory_provider_consent_required"
        else:
            raise AssertionError("disallowed user reached semantic retrieval")

        candidates = [SimpleNamespace(title="", excerpt=text) for text in (DISTRACTOR, GOLD,
                      "使用检查点恢复图运行", "资料编号应检查精确字符串", "没有足够材料时说明证据不足")]
        denied, status = await rerank_owned_hits(QUERY, candidates, user_id=OTHER)
        assert status == "disabled" and denied is candidates
        reranked = {}
        for model in RERANK:
            cfg["reranker_model"] = model
            save_rag_settings(cfg)
            order, status = await rerank_owned_hits(QUERY, candidates, user_id=OWNER)
            assert status == "ok" and {id(hit) for hit in order} == {id(hit) for hit in candidates}, status
            reranked[model] = next(i for i, hit in enumerate(order, 1) if hit is candidates[1])
        assert requests == ["embeddings"] * 3 + ["rerank"] * 2
    print(json.dumps({"status": "pass", "app_requests": requests, "embedding_model": EMBED, "dimensions": 1024,
                      "gold_chroma_rank": next(i for i, hit in enumerate(hits, 1) if hit["source"] == "memory:2"),
                      "hard_case_control_gold_rank": 2, "reranked_gold_ranks": reranked,
                      "unlisted_user_blocked": True, "encrypted_config_readback": True}))


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except Exception as exc:
        # App exceptions can contain a provider response. Never print it.
        tb = exc.__traceback__
        while tb is not None and tb.tb_next is not None:
            tb = tb.tb_next
        print(json.dumps({"status": "failed", "exception_type": type(exc).__name__,
                          "line": tb.tb_lineno if tb else None}), file=sys.stderr)
        sys.exit(1)
