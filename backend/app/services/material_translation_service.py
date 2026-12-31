"""Translate English study materials into Simplified Chinese.

The reading UI exposes a single「翻译」button for English-dominant materials.
Generation is done per bounded chunk so a 30+ page paper does not blow the
model context; results are persisted as a ``translation`` Note (same cache
pattern as deepread) and reused until the source text changes.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter, Material
from app.models.note import Note

logger = logging.getLogger(__name__)

MAX_CHARS_PER_CALL = 6000
DEFAULT_MAX_CALLS = 18
NOTE_TYPE = "translation"

SYSTEM = (
    "你是一位严谨、专业的学术资料翻译。只依据给定原文翻译，"
    "不补充原文没有的内容，也不输出解释或前后缀。"
)

PROMPT = """请把下面这段英文资料忠实翻译成简体中文。

要求：
1. 逐句完整翻译，不摘要、不删减、不合并段落；
2. 保留 Markdown 标题、列表、公式、图片引用，以及 [第 N 页] 等页码标记；
3. 专业术语准确统一，必要的英文术语可在首次出现时用括号保留；
4. 只输出译文。

原文：
---
{body}
---"""


@dataclass(slots=True)
class TranslationSegment:
    title: str
    text: str


@dataclass(slots=True)
class TranslationChunk:
    index: int
    label: str
    body: str
    heading: str | None = None


@dataclass(slots=True)
class TranslationSource:
    text: str
    fingerprint: str
    segments: list[TranslationSegment]
    chunks: list[TranslationChunk]


@dataclass(slots=True)
class TranslationResult:
    content: str
    chunks: int
    calls: int
    failed_chunks: list[int] = field(default_factory=list)


Progress = Callable[[int, int], Awaitable[None] | None]
ChunkCallback = Callable[[int, str], Awaitable[None] | None]


def source_fingerprint(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _leaf_chapter_segments(chapters: Sequence[Chapter]) -> list[TranslationSegment]:
    parents = {chapter.parent_id for chapter in chapters if chapter.parent_id is not None}
    leaves = [
        chapter
        for chapter in chapters
        if (chapter.content or "").strip() and chapter.id not in parents
    ]
    return [
        TranslationSegment(title=chapter.title or "正文", text=(chapter.content or "").strip())
        for chapter in leaves
    ]


async def load_translation_source(db: AsyncSession, material: Material) -> TranslationSource:
    """Pick the richest non-duplicated source: leaf chapters, else material body."""
    chapters = (
        await db.execute(
            select(Chapter)
            .where(Chapter.material_id == material.id)
            .order_by(Chapter.page_start.nulls_last(), Chapter.order_index.nulls_last(), Chapter.id)
        )
    ).scalars().all()
    segments = _leaf_chapter_segments(chapters)
    fallback = TranslationSegment(title=material.title or "正文", text=(material.content or "").strip())
    if not segments or sum(len(segment.text) for segment in segments) < len(fallback.text):
        segments = [fallback] if fallback.text else []
    if not segments:
        segments = [segment for segment in _leaf_chapter_segments(chapters)]
    text = "\n\n".join(segment.text for segment in segments)
    chunks = build_chunks(segments)
    return TranslationSource(
        text=text,
        fingerprint=source_fingerprint(text),
        segments=segments,
        chunks=chunks,
    )


def _split_oversized(text: str, limit: int) -> list[str]:
    pieces: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return [piece for piece in pieces if piece]


def build_chunks(
    segments: Sequence[TranslationSegment], max_chars: int = MAX_CHARS_PER_CALL
) -> list[TranslationChunk]:
    chunks: list[TranslationChunk] = []
    index = 0
    for segment in segments:
        paragraphs = [paragraph.strip() for paragraph in re.split(r"\n{2,}", segment.text) if paragraph.strip()]
        if not paragraphs:
            continue
        buffer: list[str] = []
        size = 0
        first = True

        def flush() -> None:
            nonlocal buffer, size, index, first
            if not buffer:
                return
            chunks.append(
                TranslationChunk(
                    index=index,
                    label=segment.title,
                    body="\n\n".join(buffer),
                    heading=segment.title if first else None,
                )
            )
            index += 1
            first = False
            buffer = []
            size = 0

        for paragraph in paragraphs:
            for piece in _split_oversized(paragraph, max_chars):
                extra = (2 if buffer else 0) + len(piece)
                if buffer and size + extra > max_chars:
                    flush()
                buffer.append(piece)
                size += (2 if len(buffer) > 1 else 0) + len(piece)
        flush()
    return chunks


async def _call_once(ai: Any, body: str) -> str:
    reply = await ai.chat(
        messages=[{"role": "user", "content": PROMPT.format(body=body)}],
        system_prompt=SYSTEM,
        temperature=0.2,
    )
    return (reply or "").strip()


async def _call_with_retry(ai: Any, body: str, label: str) -> str | None:
    for attempt in (1, 2):
        try:
            text = await _call_once(ai, body)
            if text:
                return text
            logger.warning("资料翻译空回复 (%s, 第 %s 次)", label, attempt)
        except Exception as exc:  # noqa: BLE001 - retry once then fail chunk
            logger.warning("资料翻译第 %s 次失败 (%s): %s", attempt, label, str(exc)[:200])
    return None


async def run_translation(
    *,
    ai: Any,
    chunks: Sequence[TranslationChunk],
    max_calls: int = DEFAULT_MAX_CALLS,
    max_concurrency: int = 4,
    progress: Progress | None = None,
    on_chunk: ChunkCallback | None = None,
) -> TranslationResult:
    chunks = list(chunks[:max_calls]) if len(chunks) > max_calls else list(chunks)
    if not chunks:
        raise ValueError("资料没有可翻译的正文")

    semaphore = asyncio.Semaphore(max(1, max_concurrency))

    async def translate_one(chunk: TranslationChunk) -> tuple[int, str | None]:
        async with semaphore:
            translated = await _call_with_retry(ai, chunk.body, chunk.label)
        return chunk.index, translated

    # Translate bounded chunks concurrently so a 30+ page paper finishes in
    # a couple of model round-trips instead of one round-trip per chunk.
    tasks = [asyncio.create_task(translate_one(chunk)) for chunk in chunks]
    results: dict[int, str | None] = {}
    failed: list[int] = []
    pieces: list[str] = []
    next_emit = 0
    completed = 0
    calls = len(chunks)
    pending: set[asyncio.Task] = set(tasks)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                index, translated = await task
                results[index] = translated
                completed += 1
            # Emit pieces strictly in source order even when a later chunk
            # returns first, so the reading panel never interleaves paragraphs.
            while next_emit < len(chunks) and next_emit in results:
                translated = results.pop(next_emit)
                chunk = chunks[next_emit]
                position = next_emit + 1
                next_emit += 1
                if translated is None:
                    failed.append(position)
                    continue
                if chunk.heading:
                    translated = f"## {chunk.heading}\n\n{translated}"
                pieces.append(translated)
                if on_chunk is not None:
                    maybe = on_chunk(position, translated)
                    if inspect.isawaitable(maybe):
                        await maybe
            if progress is not None:
                maybe = progress(completed, len(chunks))
                if inspect.isawaitable(maybe):
                    await maybe
    except Exception:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        raise

    if not pieces:
        raise RuntimeError(f"翻译失败：{len(chunks)} 段全部失败")
    content = "\n\n".join(pieces)
    if failed:
        content += "\n\n<!-- 以下段落翻译失败，请重新生成：" + ",".join(str(index) for index in failed) + " -->"
    return TranslationResult(content=content, chunks=len(chunks), calls=calls, failed_chunks=failed)


def _note_tags(source_hash: str, result: TranslationResult) -> str:
    return json.dumps(
        [
            "translation",
            "zh-CN",
            f"source:{source_hash}",
            f"chunks:{result.chunks}",
            f"calls:{result.calls}",
            f"failed:{len(result.failed_chunks)}",
        ],
        ensure_ascii=False,
    )


def build_translation_note(
    *,
    user_id: int,
    material: Material,
    content: str,
    source_hash: str,
    result: TranslationResult,
) -> Note:
    return Note(
        user_id=user_id,
        material_id=material.id,
        title=f"《{material.title or '资料'}》中文翻译",
        content=content,
        note_type=NOTE_TYPE,
        folder_path="/AI 翻译",
        tags=_note_tags(source_hash, result),
    )


def note_matches_source(note: Note, source_hash: str) -> bool:
    try:
        tags = json.loads(note.tags or "[]")
    except (TypeError, ValueError):
        return False
    return isinstance(tags, list) and f"source:{source_hash}" in tags


async def latest_translation_note(
    db: AsyncSession, *, user_id: int, material_id: int
) -> Note | None:
    return (
        await db.execute(
            select(Note)
            .where(
                Note.user_id == user_id,
                Note.material_id == material_id,
                Note.note_type == NOTE_TYPE,
            )
            .order_by(Note.updated_at.desc(), Note.id.desc())
            .limit(1)
        )
    ).scalars().first()
