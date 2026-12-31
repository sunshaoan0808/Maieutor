"""Unified retrieval router for user-scoped learning context.

The router owns cross-source routing and fusion. Individual source backends own
source-specific retrieval: the material backend may internally fuse Chroma and
keyword candidates, while this router treats the resulting material list as one
source alongside notes, confirmed memories, concepts, and learner state.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Optional, Sequence

from fastapi import HTTPException
from sqlalchemy import or_, select, Select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.concept import Concept, ConceptAlias, ConceptEdge
from app.models.learner_model import UserConceptState
from app.models.material import Chapter, Material
from app.models.note import Note, NoteLink
from app.models.memory import UserMemory
from app.services.context_store import L0, L1, L2, ContextItem, ContextStore, KeywordContextStore, SourceIds, get_context_store
from app.services.material_retrieval_backend import (
    MaterialRetrievalBackend,
    MaterialSearchScope,
    create_material_retrieval_backend,
    resolve_material_ids,
)
from app.services.memory_declaration_service import expire_memory_facts
from app.utils.error_safety import safe_exception_summary

logger = logging.getLogger(__name__)

ROUTER_SOURCE_TYPES = ("material", "note", "memory", "concept", "learner_state")
CONFIRMED_REVIEW_STATUS = "confirmed"
_QUERY_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]+", re.I)
_MAX_PAGE_NUMBER = 20000
_PAGE_SPAN_RE = re.compile(
    r"\[\s*第\s*(\d{1,5})\s*(?:[–—\-~～至]\s*(\d{1,5}))?\s*页\s*\]"
)
_CITATION_RE = re.compile(r"\[\[\s*P\.\s*(\d{1,5})\s*\]\]")
_CITATION_PLACEHOLDER = "（未在资料中定位）"


def parse_page_span(text: str | None) -> tuple[int, int] | None:
    """Return the min/max 1-based page span marked by ``[第 N 页]`` in text.

    Supports single markers, ranges (``[第 15–23 页]``) and several markers in
    one excerpt (``[第 16 页][第 17 页]``). Returns ``None`` when no valid page
    marker is present so callers can distinguish "unknown" from page 0.
    """
    if not text:
        return None
    low: int | None = None
    high: int | None = None
    for match in _PAGE_SPAN_RE.finditer(str(text)):
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if not (1 <= start <= _MAX_PAGE_NUMBER and 1 <= end <= _MAX_PAGE_NUMBER):
            continue
        start, end = (start, end) if start <= end else (end, start)
        low = start if low is None else min(low, start)
        high = end if high is None else max(high, end)
    return (low, high) if low is not None else None


def extract_citation_pages(text: str | None) -> set[int]:
    """Return the page numbers referenced by ``[[P.n]]`` tokens in an answer."""
    if not text:
        return set()
    pages: set[int] = set()
    for match in _CITATION_RE.finditer(str(text)):
        page = int(match.group(1))
        if 1 <= page <= _MAX_PAGE_NUMBER:
            pages.add(page)
    return pages


def validate_citation_pages(
    answer: str,
    allowed_pages: set[int] | frozenset[int] | None,
) -> tuple[str, int]:
    """Downgrade ``[[P.n]]`` tokens whose page was not supplied as context.

    Returns the rewritten answer and the number of degraded citations. A single
    warning line carries the metrics; no model call is involved.
    """
    allowed = set(allowed_pages or ())
    degraded = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal degraded
        page = int(match.group(1))
        if 1 <= page <= _MAX_PAGE_NUMBER and page in allowed:
            return match.group(0)
        degraded += 1
        return _CITATION_PLACEHOLDER

    rewritten = _CITATION_RE.sub(_replace, str(answer or ""))
    if degraded:
        logger.warning(
            "citation_validation degraded=%s allowed_pages=%s",
            degraded,
            len(allowed),
        )
    return rewritten, degraded


@dataclass(frozen=True)
class RetrievalHit:
    source_type: str
    source_id: int | str
    title: str
    excerpt: str
    score: float
    level: int = L1
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        if self.source_type == "material" and self.metadata.get("backend") != "context_store":
            material_id = self.metadata.get("material_id", self.source_id)
            chunk_index = self.metadata.get("chunk_index", 0)
            return f"material:{material_id}:chunk:{chunk_index}"
        return f"{self.source_type}:{self.source_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_type": self.source_type,
            "source_id": self.source_id,
            "title": self.title,
            "excerpt": self.excerpt,
            "text": self.excerpt,
            "score": round(float(self.score), 6),
            "level": self.level,
            "metadata": dict(self.metadata),
            "source": self.metadata.get("source") or self.key,
        }

    def to_material_chunk(self) -> dict[str, Any]:
        if self.source_type != "material":
            raise ValueError("Only material hits can be converted to material chunks")
        chunk = {
            "text": self.excerpt,
            "score": float(self.score),
            "material_id": int(self.metadata.get("material_id", self.source_id)),
            "material_title": self.title,
            "chunk_index": int(self.metadata.get("chunk_index", 0)),
            "source": self.metadata.get("source") or self.key,
            "backend": self.metadata.get("backend", "unknown"),
            "backend_scores": dict(self.metadata.get("backend_scores") or {}),
            "backend_ranks": dict(self.metadata.get("backend_ranks") or {}),
            "page_from": self.metadata.get("page_from"),
            "page_to": self.metadata.get("page_to"),
        }
        if self.metadata.get("degraded"):
            # The keyword fallback is a document preview, not an indexed chunk.
            chunk.update(degraded=True, retrieval_mode=self.metadata.get("retrieval_mode"), chunk_id=chunk["source"])
        return chunk


@dataclass(frozen=True)
class RetrievalDiagnostics:
    requested_sources: tuple[str, ...]
    successful_sources: tuple[str, ...]
    degraded_sources: dict[str, str]
    candidate_counts: dict[str, int]
    fusion: str
    fallback_sources: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalResponse:
    hits: list[RetrievalHit]
    diagnostics: RetrievalDiagnostics


def _query_terms(value: str) -> tuple[str, ...]:
    text = str(value or "").lower().strip()
    if not text:
        return ()
    tokens: list[str] = []
    for match in _QUERY_TOKEN_RE.finditer(text):
        token = match.group(0)
        tokens.append(token)
        if re.fullmatch(r"[\u4e00-\u9fff]+", token) and len(token) >= 4:
            tokens.extend(token[index : index + 2] for index in range(len(token) - 1))
    return tuple(dict.fromkeys(token for token in tokens if token))


def _text_score(query: str, title: str, body: str, extra: str = "") -> float:
    terms = _query_terms(query)
    if not terms:
        return 0.1
    title_l = str(title or "").lower()
    body_l = str(body or "").lower()
    extra_l = str(extra or "").lower()
    query_l = str(query or "").lower().strip()
    score = 0.0
    if query_l and query_l in title_l:
        score += 5.0
    if query_l and query_l in body_l:
        score += 3.0
    for term in terms:
        if term in title_l:
            score += 2.0
        if term in extra_l:
            score += 1.25
        if term in body_l:
            score += 0.75
    return score


_FUSION_MARKER_KEYS = (
    "rrf_score",
    "source_scores",
    "source_ranks",
    "backend_scores",
    "backend_ranks",
    "retrieval_backend",
)


def _excerpt_dedupe_key(excerpt: str) -> str:
    """Hash an excerpt after removing whitespace so page markers cannot split it."""
    normalized = re.sub(r"\s+", "", str(excerpt or ""))
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def _fusion_marker_count(metadata: dict[str, Any]) -> int:
    return sum(1 for key in _FUSION_MARKER_KEYS if metadata.get(key) not in (None, "", {}, []))


def _dedupe_fused_hits(hits: list[RetrievalHit]) -> list[RetrievalHit]:
    """Drop hits whose excerpt duplicates an earlier one of the same source type."""
    grouped: dict[tuple[str, str], list[int]] = {}
    order: list[tuple[str, str]] = []
    for index, hit in enumerate(hits):
        key = (hit.source_type, _excerpt_dedupe_key(hit.excerpt))
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(index)

    deduped: list[RetrievalHit] = []
    for key in order:
        indices = grouped[key]
        if len(indices) == 1:
            deduped.append(hits[indices[0]])
            continue
        keep_index = max(
            indices,
            key=lambda index: (
                float(hits[index].score),
                _fusion_marker_count(hits[index].metadata),
                -index,
            ),
        )
        kept = hits[keep_index]
        dropped = [hits[index] for index in indices if index != keep_index]
        metadata = dict(kept.metadata)
        metadata["duplicate_of"] = [
            hit.metadata.get("chunk_index", hit.key) for hit in dropped
        ]
        metadata["dup_count"] = len(dropped)
        page_group = [kept, *dropped]
        page_from = [
            hit.metadata["page_from"]
            for hit in page_group
            if hit.metadata.get("page_from") is not None
        ]
        page_to = [
            hit.metadata["page_to"]
            for hit in page_group
            if hit.metadata.get("page_to") is not None
        ]
        if page_from:
            metadata["page_from"] = min(page_from)
        if page_to:
            metadata["page_to"] = max(page_to)
        deduped.append(replace(kept, metadata=metadata))
    return deduped


def _context_item_to_hit(item: ContextItem) -> RetrievalHit:
    metadata = dict(item.metadata or {})
    metadata.setdefault("source", f"{item.source_type}:{item.source_id}")
    metadata.setdefault("retrieval_backend", metadata.get("retrieval_mode", "context_store"))
    return RetrievalHit(
        source_type=item.source_type,
        source_id=int(item.source_id),
        title=str(item.title or ""),
        excerpt=str(item.excerpt or ""),
        score=float(item.score or 0.0),
        metadata=metadata,
    )


def _int_or_none(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= _MAX_PAGE_NUMBER else None


def _apply_page_metadata(hit: RetrievalHit) -> RetrievalHit:
    """Persist chunk page span, preferring structured metadata over text parsing."""
    metadata = dict(hit.metadata)
    page_from = _int_or_none(metadata.get("page_from"))
    page_to = _int_or_none(metadata.get("page_to"))
    if page_from is None or page_to is None:
        span = parse_page_span(hit.excerpt)
        if span is not None:
            page_from = span[0] if page_from is None else min(page_from, span[0])
            page_to = span[1] if page_to is None else max(page_to, span[1])
    if page_from is not None:
        metadata["page_from"] = page_from
    if page_to is not None:
        metadata["page_to"] = page_to
    if metadata == hit.metadata:
        return hit
    return replace(hit, metadata=metadata)


class RetrievalRouter:
    """Route, normalize, fuse, and tier-load current-user retrieval results."""

    def __init__(
        self,
        db: AsyncSession,
        *,
        material_backend: MaterialRetrievalBackend | None = None,
        context_store: ContextStore | None = None,
        material_mode: str = "hybrid",
        rrf_k: int = 60,
    ) -> None:
        self.db = db
        self.context_store = context_store or get_context_store()
        self.material_backend = material_backend or create_material_retrieval_backend(
            db, mode=material_mode
        )
        self.rrf_k = max(1, int(rrf_k))

    async def search(
        self,
        query: str,
        *,
        user_id: int,
        source_types: Sequence[str] = ROUTER_SOURCE_TYPES,
        top_k: int = 8,
        per_source_k: int | None = None,
        material_ids: Optional[Sequence[int]] = None,
        material_id_min: int | None = None,
        material_id_max: int | None = None,
        project_id: int | None = None,
        load_level: int = L1,
    ) -> list[RetrievalHit]:
        response = await self.search_with_diagnostics(
            query,
            user_id=user_id,
            source_types=source_types,
            top_k=top_k,
            per_source_k=per_source_k,
            material_ids=material_ids,
            material_id_min=material_id_min,
            material_id_max=material_id_max,
            project_id=project_id,
            load_level=load_level,
        )
        # List-only callers cannot inspect diagnostics. For an explicit material
        # search, reserve [] for a genuine miss; optional mixed sources stay local.
        if (not response.hits and response.diagnostics.requested_sources == ("material",)
                and "material" in response.diagnostics.degraded_sources):
            raise HTTPException(503, detail={
                "code": "MATERIAL_RETRIEVAL_UNAVAILABLE", "source": "material", "degraded": True,
                "message": "资料检索暂不可用，请稍后重试。",
            })
        return response.hits

    async def search_with_diagnostics(
        self,
        query: str,
        *,
        user_id: int,
        source_types: Sequence[str] = ROUTER_SOURCE_TYPES,
        top_k: int = 8,
        per_source_k: int | None = None,
        material_ids: Optional[Sequence[int]] = None,
        material_id_min: int | None = None,
        material_id_max: int | None = None,
        project_id: int | None = None,
        load_level: int = L1,
    ) -> RetrievalResponse:
        requested = tuple(dict.fromkeys(str(source).strip() for source in source_types))
        unknown = [source for source in requested if source not in ROUTER_SOURCE_TYPES]
        if unknown:
            raise ValueError(f"Unsupported retrieval source(s): {', '.join(unknown)}")
        limit = max(1, min(int(top_k or 8), 50))
        if per_source_k is not None:
            source_limit = max(limit, min(int(per_source_k), 80))
        elif len(requested) == 1:
            source_limit = limit
        else:
            source_limit = max(limit, min(limit * 3, 80))
        if not requested:
            diagnostics = RetrievalDiagnostics(requested, (), {}, {}, "none")
            return RetrievalResponse([], diagnostics)

        results: dict[str, list[RetrievalHit]] = {}
        degraded: dict[str, str] = {}
        fallbacks: dict[str, str] = {}
        scope = MaterialSearchScope(
            user_id=user_id, material_ids=material_ids, material_id_min=material_id_min,
            material_id_max=material_id_max, project_id=project_id,
        )
        savepoint = getattr(self.db, "begin_nested", None) or nullcontext
        for source in requested:
            try:
                # Optional retrieval must never poison the request transaction.
                # PostgreSQL marks the whole transaction failed after a SQL error;
                # isolate each source behind a SAVEPOINT so a degraded source can
                # truly degrade while later reads/writes remain usable.
                async with savepoint():
                    hits = await self._search_source(
                        source, query, user_id=user_id, source_limit=source_limit, material_scope=scope,
                    )
                results[source] = hits
            except Exception as exc:
                degraded[source] = type(exc).__name__
                results[source] = []
                logger.warning(
                    "retrieval source degraded source=%s error=%s", source,
                    degraded[source] if source == "material" else safe_exception_summary(exc),
                )
                if source == "material" and str(query or "").strip():
                    # The default chunk backend already uses BM25. Use the independent
                    # canonical keyword store only after the failed savepoint rolls back.
                    try:
                        async with savepoint():
                            hits = await self._material_previews(query, scope, source_limit)
                        results[source] = hits
                        fallbacks[source] = "keyword_sql"
                    except Exception as fallback_error:
                        logger.warning("retrieval fallback failed source=material error=%s", type(fallback_error).__name__)

        # Rerank only AFTER user-scoped SQL/Chroma reads have verified owner
        # access. When disabled, preserve all existing retrieval semantics.
        from app.services.rag_rerank_service import allow_rerank_user, rerank_owned_hits
        rerank_allowed = allow_rerank_user(user_id) and bool(query.strip())
        candidate_limit = min(18, max(limit, limit * 3)) if rerank_allowed else limit
        non_empty = {source: hits for source, hits in results.items() if hits}
        if len(non_empty) <= 1:
            fused = next(iter(non_empty.values()), [])[:candidate_limit]
            fusion = "direct"
        else:
            fused = self._rrf_fuse(non_empty, candidate_limit)
            fusion = "rrf"

        if rerank_allowed:
            fused, rerank_state = await rerank_owned_hits(query, fused, user_id=user_id)
            if rerank_state == "ok":
                fusion += "+rerank"
        fused = _dedupe_fused_hits(fused)
        fused = [_apply_page_metadata(hit) for hit in fused[:limit]]

        if load_level != L1:
            loaded: list[RetrievalHit] = []
            for hit in fused:
                content = await self.load_hit(hit, user_id=user_id, level=load_level)
                loaded.append(_apply_page_metadata(replace(hit, excerpt=content, level=load_level)))
            fused = loaded

        diagnostics = RetrievalDiagnostics(
            requested_sources=requested,
            successful_sources=tuple(source for source in requested if source not in degraded),
            degraded_sources=degraded,
            candidate_counts={source: len(hits) for source, hits in results.items()},
            fusion=fusion,
            fallback_sources=fallbacks,
        )
        return RetrievalResponse(fused, diagnostics)

    async def _search_source(
        self,
        source: str,
        query: str,
        *,
        user_id: int,
        source_limit: int,
        material_scope: MaterialSearchScope,
    ) -> list[RetrievalHit]:
        if source == "material":
            return await self._search_materials(query, scope=material_scope, limit=source_limit)
        if source == "note":
            note_ids = None
            if any(value is not None for value in (material_scope.material_ids, material_scope.project_id,
                    material_scope.material_id_min, material_scope.material_id_max)):
                allowed = await resolve_material_ids(self.db, material_scope)
                if not allowed:
                    return []
                chapters = select(Chapter.id).where(Chapter.material_id.in_(allowed))
                links = select(NoteLink.note_id).where(or_(
                    (NoteLink.link_type == 'material') & NoteLink.link_id.in_(allowed),
                    (NoteLink.link_type == 'chapter') & NoteLink.link_id.in_(chapters),
                ))
                note_ids = select(Note.id).where(Note.user_id == user_id, or_(
                    Note.material_id.in_(allowed), Note.chapter_id.in_(chapters), Note.id.in_(links),
                ))
            return await self._search_context_store(query, user_id, source, source_limit, allowed_ids=note_ids)
        if source == "memory":
            return await self._search_memories(query, user_id, source_limit)
        if source == "concept":
            return await self._search_concepts(query, user_id, source_limit)
        return await self._search_learner_state(query, user_id, source_limit)

    async def _material_previews(
        self, query: str, scope: MaterialSearchScope, limit: int,
    ) -> list[RetrievalHit]:
        # ContextStore scopes to the owner, but knows nothing of selections or projects.
        allowed = None
        if any(value is not None for value in (
            scope.material_ids, scope.material_id_min, scope.material_id_max, scope.project_id,
        )):
            allowed = set(await resolve_material_ids(self.db, scope))
            if not allowed:
                return []
        previews = await self.context_store.retrieve(
            self.db, scope.user_id, query, top_k=limit, source_types=("material",),
            **({'source_ids': tuple(allowed)} if allowed is not None and isinstance(self.context_store, KeywordContextStore) else {}),
        )
        hits = []
        for item in previews:
            if item.source_type != "material" or (allowed is not None and item.source_id not in allowed):
                continue
            hit = _context_item_to_hit(item)
            if query and hit.score <= 0:  # SQL wildcard alone is not a keyword match.
                continue
            metadata = {
                **hit.metadata, "material_id": hit.source_id, "chunk_index": 0,
                "source": f"material:{hit.source_id}", "backend": "context_store",
                "score_normalization": "context_store",
            }
            if query:
                metadata.update(degraded=True, retrieval_mode="keyword_sql", project_id=scope.project_id)
            hits.append(replace(hit, metadata=metadata))
        return hits[:limit]

    async def _search_materials(
        self, query: str, *, scope: MaterialSearchScope, limit: int,
    ) -> list[RetrievalHit]:
        if not str(query or "").strip():
            return await self._material_previews("", scope, limit)
        chunks = await self.material_backend.search(query, scope=scope, top_k=limit)
        if not isinstance(chunks, list):
            raise TypeError("Expected material chunk list")
        if not chunks:
            return []

        raw_scores = [max(0.0, float(chunk.score)) for chunk in chunks]
        max_raw_score = max(raw_scores) or 1.0
        hits: list[RetrievalHit] = []
        for chunk, raw_score in zip(chunks, raw_scores):
            page_from = _int_or_none(getattr(chunk, "page_start", None))
            page_to = _int_or_none(getattr(chunk, "page_end", None))
            metadata = {
                "material_id": int(chunk.material_id),
                "chunk_index": int(chunk.chunk_index),
                "source": chunk.source,
                "backend": chunk.backend,
                "backend_scores": dict(chunk.backend_scores),
                "backend_ranks": dict(chunk.backend_ranks),
                "raw_backend_score": raw_score,
                "score_normalization": "per_query_max",
                "file_type": chunk.file_type,
                "project_id": chunk.project_id,
            }
            if page_from is not None:
                metadata["page_from"] = page_from
            if page_to is not None:
                metadata["page_to"] = page_to
            hits.append(
                RetrievalHit(
                    source_type="material",
                    source_id=int(chunk.material_id),
                    title=chunk.material_title,
                    excerpt=chunk.text,
                    score=raw_score / max_raw_score,
                    metadata=metadata,
                )
            )
        return hits

    async def _search_context_store(
        self, query: str, user_id: int, source_type: str, limit: int, *, allowed_ids: SourceIds | None = None,
    ) -> list[RetrievalHit]:
        if isinstance(allowed_ids, (tuple, list, set)) and not allowed_ids:
            return []
        kwargs = dict(top_k=limit, source_types=(source_type,))
        scoped_in_sql = (allowed_ids is not None and source_type == "note"
                         and isinstance(self.context_store, KeywordContextStore))
        if scoped_in_sql:
            # Filter before ranking, not after taking a global top-k window.
            kwargs["source_ids"] = allowed_ids
        elif allowed_ids is not None:
            if isinstance(allowed_ids, Select):
                allowed_ids = list(await self.db.scalars(allowed_ids))
            # Compatible custom context stores can be filtered after bounded retrieval.
            kwargs["top_k"] = min(80, max(limit, limit * 8))
        items = await self.context_store.retrieve(self.db, user_id, query, **kwargs)
        allowed = set(allowed_ids) if allowed_ids is not None and not scoped_in_sql else None
        return [_context_item_to_hit(item) for item in items if item.source_type == source_type
                and (allowed is None or int(item.source_id) in allowed)][:limit]

    async def _search_memories(self, query: str, user_id: int, limit: int) -> list[RetrievalHit]:
        from app.services.context_policy import ContextRequest
        from app.services.memory_context_service import select_memory_context

        rows = await select_memory_context(self.db, user_id, ContextRequest.from_query(query), limit=limit)
        return [RetrievalHit(source_type="memory", source_id=row["id"], title=row["key"],
            excerpt=row["value"][:400], score=row["score"], metadata={
                **{key: value for key, value in row.items() if key not in {"value", "evidence"}},
                "retrieval_backend": "confirmed_memory_hybrid" if row.get("source_version") else "confirmed_memory_sql",
            }) for row in rows]

    async def _search_concepts(self, query: str, user_id: int, limit: int) -> list[RetrievalHit]:
        terms = _query_terms(query)
        stmt = (
            select(Concept)
            .outerjoin(
                ConceptAlias,
                (ConceptAlias.concept_id == Concept.id) & (ConceptAlias.user_id == user_id),
            )
            .where(Concept.user_id == user_id, Concept.review_status == "confirmed")
        )
        if terms:
            clauses = []
            for term in terms[:12]:
                like = f"%{term}%"
                clauses.extend([
                    Concept.name.ilike(like), Concept.description.ilike(like), ConceptAlias.alias.ilike(like),
                ])
            stmt = stmt.where(or_(*clauses))
        result = await self.db.execute(
            stmt.distinct().order_by(Concept.updated_at.desc(), Concept.id.desc()).limit(max(limit * 5, 30))
        )
        concepts = list(result.scalars().all())
        concept_ids = [int(concept.id) for concept in concepts]
        alias_rows = (
            await self.db.execute(
                select(ConceptAlias).where(
                    ConceptAlias.user_id == user_id, ConceptAlias.concept_id.in_(concept_ids or {-1}),
                )
            )
        ).scalars().all()
        aliases_by_concept: dict[int, list[str]] = defaultdict(list)
        for alias in alias_rows:
            aliases_by_concept[int(alias.concept_id)].append(str(alias.alias or ""))
        ranked = sorted(
            concepts,
            key=lambda concept: (
                -_text_score(
                    query, str(concept.name or ""), str(concept.description or ""),
                    " ".join(aliases_by_concept.get(int(concept.id), [])),
                ),
                -int(concept.id),
            ),
        )[:limit]
        if not ranked:
            return []

        selected_ids = [int(concept.id) for concept in ranked]
        edge_result = await self.db.execute(
            select(ConceptEdge).where(
                ConceptEdge.user_id == user_id,
                ConceptEdge.review_status == "confirmed",
                or_(
                    ConceptEdge.from_concept_id.in_(selected_ids),
                    ConceptEdge.to_concept_id.in_(selected_ids),
                ),
            )
        )
        edges = list(edge_result.scalars().all())
        neighbor_ids = {int(edge.from_concept_id) for edge in edges} | {
            int(edge.to_concept_id) for edge in edges
        }
        neighbor_result = await self.db.execute(
            select(Concept).where(
                Concept.user_id == user_id, Concept.review_status == "confirmed",
                Concept.id.in_(neighbor_ids or {-1}),
            )
        )
        names = {int(item.id): str(item.name or "") for item in neighbor_result.scalars().all()}
        edges_by_concept: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            from_id = int(edge.from_concept_id)
            to_id = int(edge.to_concept_id)
            if from_id not in names or to_id not in names:
                continue
            payload = {
                "from_concept_id": from_id,
                "from_name": names[from_id],
                "to_concept_id": to_id,
                "to_name": names[to_id],
                "edge_type": edge.edge_type,
                "confidence": edge.confidence,
            }
            edges_by_concept[from_id].append(payload)
            edges_by_concept[to_id].append(payload)

        return [
            RetrievalHit(
                source_type="concept",
                source_id=int(concept.id),
                title=str(concept.name or ""),
                excerpt=str(concept.description or "")[:400],
                score=_text_score(
                    query, str(concept.name or ""), str(concept.description or ""),
                    " ".join(aliases_by_concept.get(int(concept.id), [])),
                ),
                metadata={
                    "source": f"concept:{concept.id}",
                    "concept_source": concept.source,
                    "aliases": aliases_by_concept.get(int(concept.id), []),
                    "edges": edges_by_concept.get(int(concept.id), [])[:12],
                    "retrieval_backend": "concept_graph_sql",
                },
            )
            for concept in ranked
        ]

    async def _search_learner_state(
        self, query: str, user_id: int, limit: int
    ) -> list[RetrievalHit]:
        terms = _query_terms(query)
        stmt = (
            select(UserConceptState, Concept)
            .join(Concept, Concept.id == UserConceptState.concept_id)
            .outerjoin(
                ConceptAlias,
                (ConceptAlias.concept_id == Concept.id) & (ConceptAlias.user_id == user_id),
            )
            .where(
                UserConceptState.user_id == user_id, Concept.user_id == user_id,
                Concept.review_status == "confirmed",
            )
        )
        if terms:
            clauses = []
            for term in terms[:12]:
                like = f"%{term}%"
                clauses.extend([
                    Concept.name.ilike(like), Concept.description.ilike(like), ConceptAlias.alias.ilike(like),
                ])
            stmt = stmt.where(or_(*clauses))
        result = await self.db.execute(stmt.limit(max(limit * 5, 30)))
        hits: list[RetrievalHit] = []
        for state, concept in result.unique().all():
            text_score = _text_score(query, str(concept.name or ""), str(concept.description or ""))
            state_priority = float(state.forgetting_risk or 0.0) + (
                100.0 - float(state.mastery_estimate or 0.0)
            ) / 100.0
            score = text_score + state_priority * 0.35
            summary = (
                f"掌握度 {float(state.mastery_estimate or 0.0):.1f}，"
                f"置信度 {float(state.confidence or 0.0):.2f}，"
                f"遗忘风险 {float(state.forgetting_risk or 0.0):.2f}"
            )
            if state.common_error_type:
                summary += f"，常见错误：{state.common_error_type}"
            hits.append(
                RetrievalHit(
                    source_type="learner_state",
                    source_id=int(concept.id),
                    title=str(concept.name or ""),
                    excerpt=summary,
                    score=score,
                    metadata={
                        "source": f"learner_state:{concept.id}",
                        "concept_id": int(concept.id),
                        "mastery_estimate": state.mastery_estimate,
                        "confidence": state.confidence,
                        "forgetting_risk": state.forgetting_risk,
                        "common_error_type": state.common_error_type,
                        "next_review_at": state.next_review_at,
                        "last_reviewed_at": state.last_reviewed_at,
                        "reliability": state.reliability,
                        "model_version": state.model_version,
                        "retrieval_backend": "learner_state_sql",
                    },
                )
            )
        hits.sort(key=lambda item: (-item.score, int(item.source_id)))
        return hits[:limit]

    def _rrf_fuse(
        self, results: dict[str, list[RetrievalHit]], top_k: int
    ) -> list[RetrievalHit]:
        fused_scores: dict[str, float] = defaultdict(float)
        fused: dict[str, RetrievalHit] = {}
        source_scores: dict[str, dict[str, float]] = defaultdict(dict)
        source_ranks: dict[str, dict[str, int]] = defaultdict(dict)
        for source, hits in results.items():
            seen: set[str] = set()
            for rank, hit in enumerate(hits, start=1):
                if hit.key in seen:
                    continue
                seen.add(hit.key)
                fused_scores[hit.key] += 1.0 / (self.rrf_k + rank)
                source_scores[hit.key][source] = float(hit.score)
                source_ranks[hit.key][source] = rank
                fused.setdefault(hit.key, hit)
        if not fused:
            return []
        maximum = max(fused_scores.values()) or 1.0
        ranked: list[RetrievalHit] = []
        for key, hit in fused.items():
            metadata = dict(hit.metadata)
            metadata.update(
                {
                    "original_score": hit.score,
                    "rrf_score": fused_scores[key],
                    "source_scores": source_scores[key],
                    "source_ranks": source_ranks[key],
                }
            )
            ranked.append(replace(hit, score=fused_scores[key] / maximum, metadata=metadata))
        ranked.sort(key=lambda item: (-item.score, item.source_type, str(item.source_id)))
        return ranked[:top_k]

    async def load_hit(self, hit: RetrievalHit, *, user_id: int, level: int) -> str:
        level = max(L0, min(int(level), L2))
        if level <= L0:
            return hit.title
        if level == L1:
            return hit.excerpt
        if hit.source_type == "material":
            material_id = int(hit.metadata.get("material_id", hit.source_id))
            result = await self.db.execute(
                select(Material).where(Material.id == material_id, Material.user_id == user_id)
            )
            material = result.scalar_one_or_none()
            return str(material.content or "") if material else ""
        if hit.source_type == "note":
            return await self.context_store.load_tiered(
                self.db, user_id, "note", int(hit.source_id), L2
            )
        if hit.source_type == "memory":
            await expire_memory_facts(self.db, user_id=user_id)
            from app.services.context_policy import ContextRequest
            from app.services.memory_context_service import select_memory_context
            rows = await select_memory_context(self.db, user_id, ContextRequest.from_query(""),
                limit=1, memory_ids=[int(hit.source_id)])
            return rows[0]["value"] if rows else ""
        if hit.source_type == "concept":
            result = await self.db.execute(
                select(Concept).where(
                    Concept.id == int(hit.source_id), Concept.user_id == user_id,
                    Concept.review_status == "confirmed",
                )
            )
            concept = result.scalar_one_or_none()
            if not concept:
                return ""
            edges = hit.metadata.get("edges") or []
            relation_text = "；".join(
                f"{edge.get('from_name')} -{edge.get('edge_type')}-> {edge.get('to_name')}"
                for edge in edges
            )
            return "\n".join(part for part in [str(concept.description or ""), relation_text] if part)
        if hit.source_type == "learner_state":
            serializable = {
                key: value.isoformat() if hasattr(value, "isoformat") else value
                for key, value in hit.metadata.items()
                if key not in {"source", "retrieval_backend"}
            }
            return json.dumps(serializable, ensure_ascii=False, default=str)
        return ""


async def search_retrieval_context(
    db: AsyncSession,
    *,
    user_id: int,
    query: str,
    source_types: Sequence[str] = ROUTER_SOURCE_TYPES,
    top_k: int = 8,
    **scope: Any,
) -> list[RetrievalHit]:
    """Functional facade for callers that do not need router customization."""
    return await RetrievalRouter(db).search(
        query,
        user_id=user_id,
        source_types=source_types,
        top_k=top_k,
        **scope,
    )
