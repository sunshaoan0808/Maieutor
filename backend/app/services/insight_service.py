"""Saving and reading Q&A insights for a material.

一条洞见 = 一次值得回看的问答结论：问题、答案、出处页码。写入按
(user_id, digest) 幂等，重复提问只保留一份；读取按时间倒序，供阅读器
「洞见」区展示。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.insight import MaterialInsight
from app.utils.utc import to_utc_iso

logger = logging.getLogger(__name__)

MIN_ANSWER_CHARS = 40
MAX_ANSWER_CHARS = 8000

_CITE_RE = re.compile(r"\[\[P\.(\d+)\]\]")
_REFUSAL_PREFIXES = ("抱歉", "对不起", "我无法", "无法回答", "抱歉，我")


def normalize_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()


def insight_digest(material_id: int, question: str | None, answer: str) -> str:
    payload = f"{material_id}|{normalize_text(question)}|{normalize_text(answer)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def extract_cited_pages(answer: str) -> list[int]:
    """页码按出现顺序去重，保持「先引哪页」的阅读顺序。"""
    seen: list[int] = []
    for raw in _CITE_RE.findall(answer or ""):
        try:
            page = int(raw)
        except ValueError:
            continue
        if page > 0 and page not in seen:
            seen.append(page)
    return seen


def is_insight_worthy(answer: str | None) -> bool:
    """太短的寒暄、纯拒答不值得沉淀，避免把噪声写进资料库。"""
    body = normalize_text(answer)
    if len(body) < MIN_ANSWER_CHARS:
        return False
    if body.startswith(_REFUSAL_PREFIXES) and len(body) < 240:
        return False
    return True


def insight_to_dict(row: MaterialInsight) -> dict[str, Any]:
    pages: list[int] = []
    if row.pages:
        try:
            parsed = json.loads(row.pages)
            if isinstance(parsed, list):
                pages = [int(p) for p in parsed if isinstance(p, (int, float))]
        except (ValueError, TypeError):
            pages = []
    return {
        "id": row.id,
        "material_id": row.material_id,
        "chapter_id": row.chapter_id,
        "kind": row.kind,
        "question": row.question,
        "answer": row.answer,
        "pages": pages,
        "conversation_id": row.conversation_id,
        "created_at": to_utc_iso(row.created_at) if row.created_at else None,
    }


async def save_insight(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    answer: str,
    question: str | None = None,
    chapter_id: int | None = None,
    kind: str = "qa",
    conversation_id: int | None = None,
) -> Optional[MaterialInsight]:
    """写入一条洞见；同摘要已存在时返回原记录（幂等）。"""
    body = (answer or "").strip()
    if not body:
        return None
    if len(body) > MAX_ANSWER_CHARS:
        body = body[:MAX_ANSWER_CHARS]
    digest = insight_digest(material_id, question, body)

    existing = await db.scalar(
        select(MaterialInsight).where(
            MaterialInsight.user_id == user_id,
            MaterialInsight.digest == digest,
        )
    )
    if existing is not None:
        return existing

    pages = extract_cited_pages(body)
    row = MaterialInsight(
        user_id=user_id,
        material_id=material_id,
        chapter_id=chapter_id,
        kind=kind,
        question=(question or "").strip()[:2000] or None,
        answer=body,
        pages=json.dumps(pages) if pages else None,
        conversation_id=conversation_id,
        digest=digest,
    )
    db.add(row)
    await db.flush()
    return row


async def list_insights(
    db: AsyncSession, *, user_id: int, material_id: int, limit: int = 50
) -> list[MaterialInsight]:
    safe_limit = max(1, min(int(limit or 50), 200))
    result = await db.scalars(
        select(MaterialInsight)
        .where(
            MaterialInsight.user_id == user_id,
            MaterialInsight.material_id == material_id,
        )
        .order_by(MaterialInsight.created_at.desc(), MaterialInsight.id.desc())
        .limit(safe_limit)
    )
    return list(result)


async def delete_insight(db: AsyncSession, *, user_id: int, insight_id: int) -> bool:
    row = await db.scalar(
        select(MaterialInsight).where(
            MaterialInsight.id == insight_id,
            MaterialInsight.user_id == user_id,
        )
    )
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


async def capture_turn_insight(
    *,
    sessionmaker,
    user_id: int,
    material_id: int,
    question: str | None,
    answer: str | None,
    conversation_id: int | None = None,
) -> bool:
    """对话收尾时的最佳努力落库：失败只记日志，绝不影响消息本身。"""
    if not is_insight_worthy(answer):
        return False
    try:
        async with sessionmaker() as db:
            row = await save_insight(
                db,
                user_id=user_id,
                material_id=material_id,
                answer=answer or "",
                question=question,
                conversation_id=conversation_id,
            )
            await db.commit()
            return row is not None
    except Exception as exc:  # pragma: no cover - 兜底不应改变对话结果
        logger.warning("洞见落库失败 user=%s material=%s err=%s", user_id, material_id, exc)
        return False
