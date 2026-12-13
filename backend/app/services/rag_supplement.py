"""Rule-based evidence sufficiency check and a single supplemental retrieval.

This module never calls a model. It splits a compound query into content
fragments, measures how many fragments the first retrieval actually covers and,
only when coverage is insufficient, issues exactly one extra retrieval with the
missing fragments. Callers must not loop it: one primary + one supplement is the
whole contract.
"""
from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from typing import Any, Awaitable, Callable, Iterable, Sequence

from app.config import settings
from app.utils.error_safety import safe_exception_summary

logger = logging.getLogger(__name__)

_CLAUSE_SPLIT_RE = re.compile(r"[，,。.；;！!？?:：、\s]+|以及|和|与")
_WHITESPACE_RE = re.compile(r"\s+")
_STOPWORDS = frozenset(
    {
        "以及",
        "什么",
        "怎么",
        "如何",
        "哪些",
        "哪个",
        "这个",
        "那个",
        "这份",
        "那份",
        "请问",
        "一下",
        "分别",
        "各自",
        "还是",
        "就是",
        "可以",
        "需要",
        "我们",
        "你们",
        "他们",
        "它们",
        "是否",
        "并且",
        "然后",
        "因为",
        "所以",
        "但是",
        "如果",
        "已经",
        "仍然",
        "其中",
        "关于",
        "对于",
        "根据",
        "通过",
    }
)
_DEFAULT_COVERAGE_FLOOR = 0.9
_DEFAULT_TIMEOUT_SECONDS = 0.8

_jieba_module: Any | None = None


def _tokenize(text: str) -> list[str]:
    global _jieba_module
    try:
        if _jieba_module is None:
            import jieba

            _jieba_module = jieba
        return [token.strip() for token in _jieba_module.cut(text)]
    except Exception:
        return re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9_]+", text)


def _normalize(text: Any) -> str:
    return _WHITESPACE_RE.sub("", str(text or "")).casefold()


def extract_query_fragments(query: str) -> list[str]:
    """Split a query into 2+ char content fragments, preserving first-seen order."""
    fragments: list[str] = []
    seen: set[str] = set()
    for clause in _CLAUSE_SPLIT_RE.split(str(query or "")):
        for token in _tokenize(clause):
            if len(token) < 2 or token in _STOPWORDS:
                continue
            normalized = _normalize(token)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            fragments.append(token)
    return fragments


def _hit_value(hit: Any, key: str, default: Any = None) -> Any:
    if isinstance(hit, dict):
        return hit.get(key, default)
    return getattr(hit, key, default)


def _hit_text(hit: Any) -> str:
    return str(_hit_value(hit, "text") or _hit_value(hit, "excerpt") or "")


def _excerpt_key(hit: Any) -> str:
    return _normalize(_hit_text(hit))


def _hit_similarity(hit: Any) -> float | None:
    """Prefer semantic backend scores; RRF/fused scores are not similarity."""
    metadata = _hit_value(hit, "metadata") or {}
    backend_scores = _hit_value(hit, "backend_scores")
    if backend_scores is None and isinstance(metadata, dict):
        backend_scores = metadata.get("backend_scores")
    if isinstance(backend_scores, dict):
        semantic: list[float] = []
        for value in backend_scores.values():
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            if 0.0 <= numeric <= 1.0:
                semantic.append(numeric)
        if semantic:
            return max(semantic)
    try:
        score = float(_hit_value(hit, "score"))
    except (TypeError, ValueError):
        return None
    return score if 0.0 <= score <= 1.0 else None


def needs_more_evidence(
    query: str,
    hits: Iterable[Any],
    *,
    score_threshold: float | None = None,
    coverage_floor: float = _DEFAULT_COVERAGE_FLOOR,
) -> list[str]:
    """Return the uncovered content fragments, or ``[]`` when evidence suffices."""
    hit_list = list(hits or [])
    fragments = extract_query_fragments(query)
    if not fragments:
        return []
    if not hit_list:
        return fragments

    threshold = (
        float(settings.RAG_SIMILARITY_THRESHOLD)
        if score_threshold is None
        else float(score_threshold)
    )
    scores = [score for hit in hit_list if (score := _hit_similarity(hit)) is not None]
    if scores and max(scores) < threshold:
        return fragments

    combined = "".join(_normalize(_hit_text(hit)) for hit in hit_list)
    missing = [fragment for fragment in fragments if _normalize(fragment) not in combined]
    coverage = 1.0 - (len(missing) / len(fragments))
    return missing if coverage < coverage_floor else []


def _append_unique(hits: Sequence[Any], extra: Iterable[Any]) -> tuple[list[Any], int]:
    merged = list(hits)
    seen = {_excerpt_key(hit) for hit in merged}
    seen.discard("")
    added = 0
    for hit in extra or []:
        key = _excerpt_key(hit)
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(hit)
        added += 1
    return merged, added


async def supplement_hits(
    query: str,
    hits: Iterable[Any],
    *,
    search: Callable[[str, int], Awaitable[Iterable[Any]]],
    top_k: int,
    enabled: bool | None = None,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
) -> tuple[list[Any], bool]:
    """Append one supplemental retrieval when the primary evidence is insufficient.

    Returns ``(hits, supplemented)``. ``supplemented`` is only true when a
    supplementary search was actually issued and completed within the budget.
    Any failure silently degrades to the original hits.
    """
    original = list(hits or [])
    if enabled is None:
        enabled = bool(getattr(settings, "RAG_SUPPLEMENT_ENABLED", True))
    if not enabled:
        return original, False

    missing = needs_more_evidence(query, original)
    if not missing:
        return original, False

    supplement_query = " ".join(missing)
    supplement_k = max(3, math.ceil(max(1, int(top_k or 1)) / 2))
    started = time.perf_counter()
    try:
        extra = await asyncio.wait_for(
            search(supplement_query, supplement_k), timeout=float(timeout_seconds)
        )
    except Exception as exc:
        logger.debug(
            "rag_supplement_skipped error=%s", safe_exception_summary(exc)
        )
        return original, False
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    merged, added = _append_unique(original, list(extra or []))
    logger.info(
        "rag_supplement_triggered",
        extra={
            "missing_count": len(missing),
            "original_hits": len(original),
            "new_hits": len(list(extra or [])),
            "added_hits": added,
            "supplement_query": supplement_query,
            "elapsed_ms": round(elapsed_ms, 1),
        },
    )
    return merged, True
