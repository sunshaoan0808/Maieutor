"""Opt-in SiliconFlow cross-source reranking for *already authorised* retrieval hits.

This is disabled unless a deployment explicitly permits a user id. It cannot
broaden a SQL owner scope or create facts. Provider errors fail open to the
original RRF candidates. Queries, documents, and credentials are never logged.
"""
from __future__ import annotations

import math
from urllib.parse import urlsplit

import httpx

from app.ai.rag_service import load_rag_settings
from app.config import settings
from app.utils.outbound_transport import create_ai_http_client

SUPPORTED_MODELS = frozenset({
    "Qwen/Qwen3-Reranker-0.6B",
    "Qwen/Qwen3-Reranker-4B",
    "BAAI/bge-reranker-v2-m3",
})
SILICONFLOW_HOST = "api.siliconflow.cn"
MAX_CANDIDATES = 18
MAX_DOCUMENT_CHARS = 1000
MAX_QUERY_CHARS = 500


def allow_rerank_user(user_id: int) -> bool:
    if not settings.RETRIEVAL_RERANK_ENABLED:
        return False
    ids = str(settings.RETRIEVAL_RERANK_ALLOWED_USER_IDS or "").split(",")
    return str(int(user_id)) in {s.strip() for s in ids if s.strip().isdigit()}


def valid_provider_base_url(value: str) -> str | None:
    parsed = urlsplit((value or "").rstrip("/"))
    if (
        parsed.scheme != "https" or parsed.hostname != SILICONFLOW_HOST
        or parsed.username is not None or parsed.password is not None
        or parsed.port not in (None, 443) or parsed.query or parsed.fragment
        or parsed.path not in ("", "/", "/v1")
    ):
        return None
    return "https://api.siliconflow.cn/v1"


def parse_rerank_indices(payload: object, length: int) -> list[int]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("invalid_rerank_response")
    found: list[int] = []
    for result in payload["results"]:
        if not isinstance(result, dict):
            raise ValueError("invalid_rerank_result")
        idx = result.get("index")
        score = result.get("relevance_score")
        if type(idx) is not int or not 0 <= idx < length:
            raise ValueError("invalid_rerank_index")
        if isinstance(score, bool) or not isinstance(score, (float, int)) or not math.isfinite(score):
            raise ValueError("invalid_rerank_score")
        if idx in found:
            raise ValueError("duplicate_rerank_index")
        found.append(idx)
    if not found:
        raise ValueError("empty_rerank_result")
    return found


async def rerank_owned_hits(
    query: str, hits: list, *,
    user_id: int,
    http_client: httpx.AsyncClient | None = None,
) -> tuple[list, str]:
    """Return provider-ranked *same objects*, or unchanged hits and a safe status.

    No raw input is included in the returned status. Clients may use this for
    diagnostics without leaking private learning material.
    """
    if not allow_rerank_user(user_id) or not query.strip() or len(hits) < 2:
        return hits, "disabled"
    saved = load_rag_settings(user_id=int(user_id))
    key = str(saved.get("api_key") or "")
    base = valid_provider_base_url(str(saved.get("base_url") or ""))
    model = str(saved.get("reranker_model") or settings.RETRIEVAL_RERANK_MODEL)
    if not key or not base or model not in SUPPORTED_MODELS:
        return hits, "unconfigured"
    bounded = list(hits[:MAX_CANDIDATES])
    documents = [(str(item.title) + "\n" + str(item.excerpt))[:MAX_DOCUMENT_CHARS] for item in bounded]
    data = {
        "model": model,
        "query": query[:MAX_QUERY_CHARS],
        "documents": documents,
        "top_n": len(documents),
        "return_documents": False,
    }
    try:
        if http_client is None:
            async with create_ai_http_client(
                timeout=httpx.Timeout(settings.RETRIEVAL_RERANK_TIMEOUT_SECONDS),
            ) as client:
                response = await client.post(
                    base + "/rerank", headers={"Authorization": "Bearer " + key}, json=data,
                )
        else:
            response = await http_client.post(
                base + "/rerank", headers={"Authorization": "Bearer " + key}, json=data,
            )
        response.raise_for_status()
        order = parse_rerank_indices(response.json(), len(bounded))
        # Omitted documents retain their original RRF order; no new content,
        # no duplicates, no foreign-user items from an untrusted API response.
        remaining = [i for i in range(len(bounded)) if i not in order]
        return [bounded[i] for i in (order + remaining)] + list(hits[MAX_CANDIDATES:]), "ok"
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return hits, "degraded"
