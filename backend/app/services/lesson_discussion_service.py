"""讨论课服务：读历史/今日算力、翻书+联网检索、生成回复、引用校验与落库。

只写 `lesson_discussion_turns`，不碰学习进度/报告表。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, AsyncIterator

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.i18n import language_instruction, user_locale
from app.models.lesson_discussion import LessonDiscussionTurn
from app.models.material import Chapter
from app.schemas.lesson import (
    LessonDiscussionCitation,
    LessonDiscussionLine,
    LessonDiscussionOut,
    LessonDiscussionTurnOut,
)
from app.services import lesson_wrapup_service
from app.services.lesson_discussion_ai import generate_discussion_payload
from app.services.material_retrieval_backend import (
    MaterialSearchScope,
    create_material_retrieval_backend,
)
from app.services.web_search import search_web
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db

logger = logging.getLogger(__name__)

CST = timezone(timedelta(hours=8))
TURN_HISTORY_LIMIT = 50
BOOK_TOP_K = 6
WEB_LIMIT = 4
WEB_TIMEOUT = 6.0
QUOTE_LIMIT = 160
ERROR_MESSAGE = "同伴们没能答上来，请再试一次"

_TIME_SENSITIVE_RE = re.compile(
    r"最新|今天|今年|现在|最近|新闻|价格|行情|天气|实时|"
    r"current|latest|today|news|price",
    re.IGNORECASE,
)


# ---- 时间 / 今日算力（东八区零点清零） ----------------------------------


def today_cst(now: datetime | None = None) -> date:
    reference = now or utc_now_db()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    return reference.astimezone(CST).date()


def today_cst_bounds_utc_db(now: datetime | None = None) -> tuple[datetime, datetime]:
    reference = now or utc_now_db()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    local_date = reference.astimezone(CST).date()
    start_cst = datetime(local_date.year, local_date.month, local_date.day, tzinfo=CST)
    end_cst = start_cst + timedelta(days=1)
    start_utc = start_cst.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_cst.astimezone(timezone.utc).replace(tzinfo=None)
    return start_utc, end_utc


async def today_tokens_for_user(
    db: AsyncSession, user_id: int, *, now: datetime | None = None
) -> int:
    start, end = today_cst_bounds_utc_db(now)
    total = await db.scalar(
        select(func.coalesce(func.sum(LessonDiscussionTurn.tokens_used), 0)).where(
            LessonDiscussionTurn.user_id == user_id,
            LessonDiscussionTurn.created_at >= start,
            LessonDiscussionTurn.created_at < end,
        )
    )
    return int(total or 0)


# ---- 读接口 ---------------------------------------------------------------


def _turn_out(row: LessonDiscussionTurn) -> LessonDiscussionTurnOut:
    lines = [
        LessonDiscussionLine(
            speaker=str(line.get("speaker") or ""),
            text=str(line.get("text") or ""),
            kind=str(line.get("kind") or "speech"),
        )
        for line in (row.lines or [])
        if isinstance(line, dict)
    ]
    citations = [
        LessonDiscussionCitation(
            kind=str(item.get("kind") or ""),
            title=str(item.get("title") or ""),
            quote=str(item.get("quote") or ""),
            material_id=item.get("material_id"),
            page_no=item.get("page_no"),
            url=item.get("url"),
        )
        for item in (row.citations or [])
        if isinstance(item, dict)
    ]
    return LessonDiscussionTurnOut(
        id=int(row.id),
        question=row.question or "",
        lines=lines,
        citations=citations,
        tokens_used=int(row.tokens_used or 0),
        model=str(row.model or ""),
        created_at=row.created_at,
    )


def _turn_to_dict(row: LessonDiscussionTurn) -> dict:
    out = _turn_out(row)
    return {
        "id": out.id,
        "question": out.question,
        "lines": [line.model_dump() for line in out.lines],
        "citations": [item.model_dump() for item in out.citations],
        "tokens_used": out.tokens_used,
        "model": out.model,
        "created_at": to_utc_iso(out.created_at) if out.created_at else None,
    }


async def get_discussion(
    db: AsyncSession, user_id: int, chapter_id: int, *, now: datetime | None = None
) -> LessonDiscussionOut:
    chapter, _material = await lesson_wrapup_service.owned_chapter(db, user_id, chapter_id)
    wrapup = await lesson_wrapup_service.get_wrapup(db, user_id, chapter_id)
    raw_lines = wrapup.group_lines if wrapup is not None and isinstance(wrapup.group_lines, list) else []
    lines = [
        LessonDiscussionLine(
            speaker=str(line.get("speaker") or ""),
            text=str(line.get("text") or ""),
            kind=str(line.get("kind") or "speech"),
        )
        for line in raw_lines
        if isinstance(line, dict)
    ]

    rows = list(
        (
            await db.scalars(
                select(LessonDiscussionTurn)
                .where(
                    LessonDiscussionTurn.user_id == user_id,
                    LessonDiscussionTurn.chapter_id == chapter_id,
                )
                .order_by(LessonDiscussionTurn.id.desc())
                .limit(TURN_HISTORY_LIMIT)
            )
        ).all()
    )
    rows.reverse()
    turns = [_turn_out(row) for row in rows]
    reference = now or utc_now_db()
    return LessonDiscussionOut(
        chapter_id=chapter_id,
        title=str(chapter.title or ""),
        ready=bool(lines or turns),
        lines=lines,
        turns=turns,
        today_tokens=await today_tokens_for_user(db, user_id, now=reference),
        today=today_cst(reference).isoformat(),
        generated_at=wrapup.updated_at if wrapup is not None else None,
    )


# ---- 检索 -----------------------------------------------------------------


def needs_web_search(question: str, has_book_hits: bool) -> bool:
    if not has_book_hits:
        return True
    return bool(_TIME_SENSITIVE_RE.search(question or ""))


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    return text if len(text) <= limit else text[:limit]


async def _search_books(db: AsyncSession, user_id: int, question: str) -> list[dict]:
    try:
        backend = create_material_retrieval_backend(db, mode="keyword")
        hits = await backend.search(
            question, scope=MaterialSearchScope(user_id=user_id), top_k=BOOK_TOP_K
        )
    except Exception as exc:  # 检索失败不该让讨论课整体失败
        logger.warning("discussion book retrieval failed: %s", exc)
        return []

    books: list[dict] = []
    for hit in hits or []:
        text = str(getattr(hit, "text", "") or "").strip()
        if not text:
            continue
        page_start = getattr(hit, "page_start", None)
        try:
            page_no = int(page_start) if page_start is not None else None
        except (TypeError, ValueError):
            page_no = None
        books.append(
            {
                "material_id": int(getattr(hit, "material_id", 0) or 0),
                "title": str(getattr(hit, "material_title", "") or "").strip(),
                "page_no": page_no,
                "text": text,
            }
        )
    return books


async def _search_web(question: str) -> list[dict]:
    try:
        results = await search_web(question, limit=WEB_LIMIT, timeout=WEB_TIMEOUT)
    except Exception as exc:  # 联网失败吞掉，继续给无联网答案
        logger.warning("discussion web search failed: %s", exc)
        return []
    web_results: list[dict] = []
    for item in results or []:
        title = str(getattr(item, "title", "") or "").strip()
        url = str(getattr(item, "url", "") or "").strip()
        snippet = str(getattr(item, "snippet", "") or "").strip()
        if not title and not url:
            continue
        web_results.append({"title": title, "url": url, "snippet": snippet})
    return web_results


# ---- 引用 -----------------------------------------------------------------


def build_citations(
    payload, books: list[dict], web_results: list[dict]
) -> list[dict]:
    """只按模型实际 used_* 下标从真实检索结果生成引用；quote 截 160 字。"""
    citations: list[dict] = []
    seen_books: set[int] = set()
    for index in payload.used_books:
        if index in seen_books:
            continue
        seen_books.add(index)
        if index < 0 or index >= len(books):
            continue
        book = books[index]
        citations.append(
            {
                "kind": "book",
                "title": _clip(book.get("title"), 200),
                "quote": _clip(book.get("text"), QUOTE_LIMIT),
                "material_id": book.get("material_id"),
                "page_no": book.get("page_no"),
                "url": None,
            }
        )
    seen_web: set[int] = set()
    for index in payload.used_web:
        if index in seen_web:
            continue
        seen_web.add(index)
        if index < 0 or index >= len(web_results):
            continue
        item = web_results[index]
        citations.append(
            {
                "kind": "web",
                "title": _clip(item.get("title"), 200),
                "quote": _clip(item.get("snippet"), QUOTE_LIMIT),
                "material_id": None,
                "page_no": None,
                "url": item.get("url"),
            }
        )
    return citations


def _model_name(provider) -> str:
    for attr in ("model", "model_name", "name"):
        value = getattr(provider, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()[:120]
    return "unknown"


def _provider_tokens(provider) -> int:
    getter = getattr(provider, "get_last_usage", None)
    if not callable(getter):
        return 0
    try:
        usage = getter() or {}
    except Exception:
        return 0
    if not isinstance(usage, dict):
        return 0
    try:
        return max(0, int(usage.get("total_tokens") or 0))
    except (TypeError, ValueError):
        return 0


def _sse(payload: dict) -> str:
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


# ---- SSE 生成 -------------------------------------------------------------


async def stream_discussion(
    db: AsyncSession,
    user_id: int,
    chapter_id: int,
    material_id: int,
    question: str,
) -> AsyncIterator[str]:
    # 契约：立即发 reading_books（随后开始翻书检索）
    yield _sse({"event": "stage", "stage": "reading_books"})

    try:
        roster = await lesson_wrapup_service._roster(db, user_id)
    except Exception as exc:
        logger.warning("discussion roster lookup failed: %s", exc)
        roster = []

    books = await _search_books(db, user_id, question)

    web_results: list[dict] = []
    if needs_web_search(question, bool(books)):
        yield _sse({"event": "stage", "stage": "searching_web"})
        web_results = await _search_web(question)

    chapter_title = str(
        await db.scalar(select(Chapter.title).where(Chapter.id == chapter_id)) or ""
    )

    context = {
        "question": question,
        "roster": roster,
        "chapter_title": chapter_title,
        "books": [
            {"index": i, **book} for i, book in enumerate(books)
        ],
        "web_results": [
            {"index": i, **item} for i, item in enumerate(web_results)
        ],
    }

    provider = None
    try:
        try:
            provider = await AIProviderFactory.create_provider(
                db=db, scenario="review", user_id=user_id
            )
            language = language_instruction(await user_locale(db, user_id))
            clearer = getattr(provider, "clear_last_usage", None)
            if callable(clearer):
                clearer()
            # 外部耗时调用前结束读事务
            await db.commit()
            payload = await generate_discussion_payload(provider, context, language)
            tokens_used = _provider_tokens(provider)
            model_name = _model_name(provider)
        except Exception as exc:
            logger.warning("discussion generation failed chapter=%s: %s", chapter_id, exc)
            await db.rollback()
            yield _sse({"event": "error", "message": ERROR_MESSAGE})
            return
    finally:
        if provider is not None:
            await close_provider_safely(provider)

    lines = [line.model_dump() for line in payload.lines]
    citations = build_citations(payload, books, web_results)

    try:
        await lock_user_mutation(db, user_id)
        row = LessonDiscussionTurn(
            user_id=user_id,
            material_id=int(material_id),
            chapter_id=chapter_id,
            question=question,
            lines=lines,
            citations=citations,
            tokens_used=tokens_used,
            model=model_name,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        today_tokens = await today_tokens_for_user(db, user_id)
        turn = _turn_to_dict(row)
    except Exception as exc:
        logger.warning("discussion persist failed chapter=%s: %s", chapter_id, exc)
        await db.rollback()
        yield _sse({"event": "error", "message": ERROR_MESSAGE})
        return

    yield _sse({"event": "result", "turn": turn, "today_tokens": today_tokens})
