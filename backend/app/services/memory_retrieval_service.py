"""Bounded multi-granularity recall with source-version revalidation."""
from __future__ import annotations

from dataclasses import dataclass
import asyncio
from time import perf_counter

from app.config import settings
from app.services.memory_source_service import MemoryDocument, source_documents


@dataclass(frozen=True)
class MemoryCandidate:
    document: MemoryDocument
    retrieved_by: tuple[str, ...]
    score: float = 0.0

    def manifest(self):
        return {"source": self.document.source, "source_version": self.document.version,
                "kind": self.document.kind, "retrieved_by": list(self.retrieved_by)}


def needs_associative_recall(query: str) -> bool:
    text = query.casefold()
    return any(term in text for term in (
        "变化", "趋势", "哪些方法", "尝试过", "多次", "最近几次", "关联", "相比",
        "以前和现在", "一直", "progress over", "changed", "trend", "tried", "compare"))


def wants_history(query: str) -> bool:
    return needs_associative_recall(query) or any(term in query.casefold() for term in (
        "上次", "之前", "继续", "还记得", "卡点", "没懂", "回顾", "历史", "previous", "last time", "continue"))


async def semantic_candidates(db, user_id, request, *, kinds, current_id=None, limit=30):
    if not settings.MEMORY_SEMANTIC_ENABLED or not request.query.strip():
        return [], {"status": "disabled", "elapsed_ms": 0}
    from app.services.memory_embedding_service import memory_semantic_user_allowed
    if not memory_semantic_user_allowed(user_id):
        return [], {"status": "consent_required", "elapsed_ms": 0}
    started = perf_counter()
    try:
        from app.services.memory_embedding_service import get_memory_index
        from app.services.memory_io_budget import remaining_timeout
        timeout = remaining_timeout(settings.MEMORY_RETRIEVAL_TIMEOUT_SECONDS)
        hits = await asyncio.wait_for(get_memory_index().query(user_id=user_id, text=request.query,
                                              kinds=kinds, limit=limit), timeout=timeout)
        # Index payloads are IDs only. No query/key overlap is required here.
        documents = await source_documents(db, user_id, request,
            sources=[h["source"] for h in hits if isinstance(h.get("source"), str)],
            current_id=current_id, limit=limit)
        by_source = {doc.source: doc for doc in documents}
        valid = []
        for hit in hits:
            doc = by_source.get(hit.get("source"))
            if doc and doc.kind in kinds and doc.version == hit.get("source_version"):
                valid.append(MemoryCandidate(doc, ("semantic",), float(hit["score"])))
        return valid, {"status": "ok", "hits": len(valid), "rejected": len(hits) - len(valid),
                       "elapsed_ms": round((perf_counter() - started) * 1000, 2)}
    except Exception as exc:
        return [], {"status": "degraded", "error_type": type(exc).__name__,
                    "elapsed_ms": round((perf_counter() - started) * 1000, 2)}


def fuse_candidates(lexical, semantic, *, limit):
    """RRF uses ranks instead of comparing incomparable lexical/vector scores."""
    scores, docs, methods, order = {}, {}, {}, {}
    for label, candidates in (("lexical", lexical), ("semantic", semantic)):
        seen = set()
        for rank, candidate in enumerate(candidates):
            key = candidate.document.source
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (60 + rank + 1)
            docs[key] = candidate.document
            methods.setdefault(key, set()).update(candidate.retrieved_by)
            order.setdefault(key, len(order))
    ranked = sorted(scores, key=lambda key: (-scores[key], order[key]))
    return [MemoryCandidate(docs[key], tuple(sorted(methods[key])), scores[key])
            for key in ranked[:max(1, min(int(limit), 60))]]


async def augment_memory_results(db, user_id, request, lexical, *, limit, diagnostics=None):
    semantic, semantic_status = await semantic_candidates(db, user_id, request, kinds=("memory",), limit=30)
    if diagnostics is not None:
        diagnostics["semantic"] = semantic_status
    if not semantic:
        return lexical
    # Build fingerprints through canonical SQL DTOs, not through query-specific scores.
    from app.services.memory_source_service import source_documents
    documents = await source_documents(db, user_id, request,
        sources=[row["source"] for row in lexical], limit=30)
    by_source = {doc.source: doc for doc in documents}
    candidates = [MemoryCandidate(by_source[row["source"]], ("lexical",))
                  for row in lexical if row["source"] in by_source]
    merged = fuse_candidates(candidates, semantic, limit=limit)
    return [{**candidate.document.content,
             "score": candidate.score, "retrieved_by": list(candidate.retrieved_by),
             "source_version": candidate.document.version}
            for candidate in merged]


async def recall_history(db, user_id, request, *, current_id=None, limit=6):
    started = perf_counter()
    if not settings.MEMORY_MULTIGRAIN_ENABLED or not request.query.strip():
        return [], {"status": "disabled"}
    documents = await source_documents(db, user_id, request, query=request.query,
        current_id=current_id, limit=max(3, min(30, limit * 3)), kinds=("history", "raw"))
    # Facts and validated experiences have their existing dedicated consumers.
    from app.services.context_policy import relevance
    documents.sort(key=lambda doc: relevance(request.query, doc.text), reverse=True)
    lexical = [MemoryCandidate(doc, ("lexical",)) for doc in documents if doc.kind in ("history", "raw")]
    semantic, diagnostics = await semantic_candidates(db, user_id, request,
        kinds=("history", "raw"), current_id=current_id, limit=30)
    selected = fuse_candidates(lexical, semantic, limit=limit)
    return selected, {"status": "ok", "semantic": diagnostics,
        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
        "candidates": [item.manifest() for item in selected]}


def excerpt_content(document, query, *, max_chars=1800):
    """Keep a query-centered excerpt and a pointer to its full source."""
    content = dict(document.content)
    text = content.get("text")
    if document.kind not in ("raw", "history") or not isinstance(text, str) or len(text) <= max_chars:
        return content
    from app.services.context_policy import query_terms
    terms = sorted(query_terms(query), key=len, reverse=True)
    position = next((text.casefold().find(term) for term in terms if term in text.casefold()), 0)
    start = max(0, min(position - max_chars // 3, len(text) - max_chars))
    content.update(text=text[start:start + max_chars], excerpt_start=start,
                   excerpt_end=start + max_chars, total_chars=len(text), truncated=True)
    return content
