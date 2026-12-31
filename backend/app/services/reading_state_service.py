"""Persistence operations for owner-scoped reader state.

三套数据（阅读进度 / 书签 / 批注）都按 ``user_id + material_id`` 过滤，
越权与不存在一律在 router 层映射成 404，service 只返回 None / False。

除了字符偏移，每套记录还保存一个"兜底锚点"：正文片段 + 前后文 + 正文指纹。
正文重新解析后偏移会漂移，客户端可以拿片段在当前正文里重新定位，并把
``relocated`` 标出来（思路来自 Readium/W3C TextQuote，自行实现）。
"""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reading_state import (
    MaterialAnnotation,
    MaterialBookmark,
    MaterialReadingProgress,
)

MAX_QUOTE_LENGTH = 2000
MAX_BODY_LENGTH = 5000
MAX_LABEL_LENGTH = 200
MAX_CHAPTER_TITLE_LENGTH = 200
MAX_ANCHOR_QUOTE = 240
MAX_ANCHOR_AFFIX = 80
MAX_CONTENT_HASH = 40
MAX_DEVICE_ID = 64
DEFAULT_COLOR = "amber"


def _offset(value: Any, *, default: int = -1) -> int:
    """把任意输入收敛成整数偏移；非法值回落到 default。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    if default == -1:
        # 批注允许 -1 表示"没有精确偏移"，其余负数同样视为无偏移
        return parsed if parsed >= -1 else -1
    return parsed if parsed >= 0 else default


def _percent(value: Any) -> float:
    """阅读百分比夹在 0~100，非法值归零。"""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    if parsed != parsed:  # NaN
        return 0.0
    return min(100.0, max(0.0, parsed))


def _quote(value: str) -> str:
    return (value or "").strip()[:MAX_QUOTE_LENGTH]


def _body(value: str) -> str:
    return (value or "").strip()[:MAX_BODY_LENGTH]


def _label(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return str(value).strip()[:MAX_LABEL_LENGTH]


def _chapter_title(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:MAX_CHAPTER_TITLE_LENGTH]


def _snippet(value: Optional[str], limit: int = MAX_ANCHOR_QUOTE) -> Optional[str]:
    """锚点片段：保留原始空白（比对时才有意义），只做首尾裁剪。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:limit]


def _affix(value: Optional[str]) -> Optional[str]:
    return _snippet(value, MAX_ANCHOR_AFFIX)


def _content_hash(value: Optional[str]) -> Optional[str]:
    """客户端给的正文指纹（sha1/fnv 等十六进制），只做清洗不做校验。"""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if not all(ch in "0123456789abcdef" for ch in text):
        return None
    return text[:MAX_CONTENT_HASH]


def _mode(value: Optional[str]) -> Optional[str]:
    """阅读模式只认 text / pdf / epub。

    pdf 的 offset 是页码，epub 的 offset 是 spine 序号（章节索引），
    text 的 offset 是正文内字符偏移。
    """
    if value is None:
        return None
    text = str(value).strip().lower()
    return text if text in ("text", "pdf", "epub") else None


def _device_id(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text[:MAX_DEVICE_ID] or None


# ---------------------------------------------------------------------------
# 阅读进度（每人每资料一条，upsert）
# ---------------------------------------------------------------------------
async def get_progress(
    db: AsyncSession, *, user_id: int, material_id: int
) -> Optional[MaterialReadingProgress]:
    return await db.scalar(
        select(MaterialReadingProgress).where(
            MaterialReadingProgress.user_id == int(user_id),
            MaterialReadingProgress.material_id == int(material_id),
        )
    )


async def upsert_progress(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    offset: int = 0,
    percent: float = 0,
    chapter_title: Optional[str] = None,
    quote: Optional[str] = None,
    quote_prefix: Optional[str] = None,
    quote_suffix: Optional[str] = None,
    content_hash: Optional[str] = None,
    device_id: Optional[str] = None,
    mode: Optional[str] = None,
    locator: Optional[str] = None,
) -> MaterialReadingProgress:
    """先查后写：已有记录就地更新，没有则插入一条。"""
    normalized_offset = _offset(offset, default=0)
    normalized_percent = _percent(percent)
    normalized_title = _chapter_title(chapter_title)
    normalized_quote = _snippet(quote)
    normalized_prefix = _affix(quote_prefix)
    normalized_suffix = _affix(quote_suffix)
    normalized_hash = _content_hash(content_hash)
    normalized_device = _device_id(device_id)
    normalized_mode = _mode(mode)
    normalized_locator = (locator or None) and str(locator)[:2048]

    row = await get_progress(db, user_id=user_id, material_id=material_id)
    if row is None:
        row = MaterialReadingProgress(
            user_id=int(user_id),
            material_id=int(material_id),
            offset=normalized_offset,
            percent=normalized_percent,
            chapter_title=normalized_title,
            quote=normalized_quote,
            quote_prefix=normalized_prefix,
            quote_suffix=normalized_suffix,
            content_hash=normalized_hash,
            device_id=normalized_device,
            mode=normalized_mode,
            locator=normalized_locator,
        )
        db.add(row)
    else:
        row.offset = normalized_offset
        row.percent = normalized_percent
        row.chapter_title = normalized_title
        row.quote = normalized_quote
        row.quote_prefix = normalized_prefix
        row.quote_suffix = normalized_suffix
        row.content_hash = normalized_hash
        row.device_id = normalized_device
        row.mode = normalized_mode
        row.locator = normalized_locator
    await db.flush()
    await db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# 书签
# ---------------------------------------------------------------------------
async def list_bookmarks(
    db: AsyncSession, *, user_id: int, material_id: int
) -> list[MaterialBookmark]:
    result = await db.execute(
        select(MaterialBookmark)
        .where(
            MaterialBookmark.user_id == int(user_id),
            MaterialBookmark.material_id == int(material_id),
        )
        .order_by(MaterialBookmark.offset.asc(), MaterialBookmark.id.asc())
    )
    return list(result.scalars().all())


async def create_bookmark(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    offset: int = 0,
    percent: float = 0,
    label: Optional[str] = None,
    chapter_title: Optional[str] = None,
    quote: Optional[str] = None,
    quote_prefix: Optional[str] = None,
    quote_suffix: Optional[str] = None,
    content_hash: Optional[str] = None,
    locator: Optional[str] = None,
) -> MaterialBookmark:
    row = MaterialBookmark(
        user_id=int(user_id),
        material_id=int(material_id),
        offset=_offset(offset, default=0),
        percent=_percent(percent),
        label=_label(label),
        chapter_title=_chapter_title(chapter_title),
        quote=_snippet(quote),
        quote_prefix=_affix(quote_prefix),
        quote_suffix=_affix(quote_suffix),
        content_hash=_content_hash(content_hash),
        locator=(locator or None) and str(locator)[:2048],
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def delete_bookmark(
    db: AsyncSession, *, user_id: int, bookmark_id: int
) -> bool:
    row = await db.scalar(
        select(MaterialBookmark).where(
            MaterialBookmark.id == int(bookmark_id),
            MaterialBookmark.user_id == int(user_id),
        )
    )
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


# ---------------------------------------------------------------------------
# 批注
# ---------------------------------------------------------------------------
async def list_annotations(
    db: AsyncSession, *, user_id: int, material_id: int
) -> list[MaterialAnnotation]:
    result = await db.execute(
        select(MaterialAnnotation)
        .where(
            MaterialAnnotation.user_id == int(user_id),
            MaterialAnnotation.material_id == int(material_id),
        )
        .order_by(MaterialAnnotation.start_offset.asc(), MaterialAnnotation.id.asc())
    )
    return list(result.scalars().all())


async def create_annotation(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    quote: str,
    body: str,
    start_offset: int = -1,
    end_offset: int = -1,
    color: Optional[str] = None,
    chapter_title: Optional[str] = None,
    quote_prefix: Optional[str] = None,
    quote_suffix: Optional[str] = None,
    content_hash: Optional[str] = None,
    locator: Optional[str] = None,
) -> MaterialAnnotation:
    row = MaterialAnnotation(
        user_id=int(user_id),
        material_id=int(material_id),
        quote=_quote(quote),
        body=_body(body),
        start_offset=_offset(start_offset),
        end_offset=_offset(end_offset),
        color=(color or DEFAULT_COLOR)[:16],
        chapter_title=_chapter_title(chapter_title),
        quote_prefix=_affix(quote_prefix),
        quote_suffix=_affix(quote_suffix),
        content_hash=_content_hash(content_hash),
        locator=(locator or None) and str(locator)[:2048],
    )
    db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def update_annotation(
    db: AsyncSession,
    *,
    user_id: int,
    annotation_id: int,
    fields: dict[str, Any],
) -> Optional[MaterialAnnotation]:
    row = await db.scalar(
        select(MaterialAnnotation).where(
            MaterialAnnotation.id == int(annotation_id),
            MaterialAnnotation.user_id == int(user_id),
        )
    )
    if row is None:
        return None
    if fields.get("body") is not None:
        row.body = _body(fields["body"])
    if fields.get("color") is not None:
        row.color = str(fields["color"])[:16]
    await db.flush()
    await db.refresh(row)
    return row


async def delete_annotation(
    db: AsyncSession, *, user_id: int, annotation_id: int
) -> bool:
    row = await db.scalar(
        select(MaterialAnnotation).where(
            MaterialAnnotation.id == int(annotation_id),
            MaterialAnnotation.user_id == int(user_id),
        )
    )
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True
