"""Periodic, fail-safe garbage collection for orphaned uploaded user images.

Only targets files inside ``uploads/images/{user_id}/`` that:
1. Are strictly older than ``min_age_days`` (default 7 days) by mtime;
2. Are NOT background wallpaper uploads (``bg_*``, stored in client preferences);
3. Are NOT referenced in any persisted database entity owned by that user.

Stale aborted upload temp files (``.upload-*.tmp`` older than 24h) are also
reclaimed. Any database query error aborts deletion for that user (fail-safe).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage
from app.models.chat_ui_block import ChatUIBlock
from app.models.coach import CoachPreference
from app.models.coach_persona import CoachPersona
from app.models.material import Chapter, Material
from app.models.memory import UserMemory
from app.models.note import Note
from app.models.question import Question
from app.models.side_thread import ChatSideThread
from app.utils.error_safety import safe_exception_summary
from app.utils.paths import get_images_dir

logger = logging.getLogger(__name__)

DEFAULT_MIN_AGE_DAYS = 7
DEFAULT_STALE_TMP_AGE_SECONDS = 24 * 3600
DEFAULT_GC_INTERVAL_SECONDS = 24 * 3600
DEFAULT_STARTUP_GRACE_SECONDS = 600
DEFAULT_MAX_DELETE_PER_CYCLE = 500
BACKGROUND_IMAGE_PREFIX = "bg_"

_IMAGE_REF_RE = re.compile(
    r"(?:(?:/api/)?uploads/images/)(\d+)/([A-Za-z0-9._-]{1,160})",
    re.IGNORECASE,
)


def _extract_filenames_for_user(value: Any, user_id: int, out: set[str]) -> None:
    if value is None:
        return
    text = value if isinstance(value, str) else str(value)
    if "uploads/images/" not in text.lower():
        return
    uid_str = str(user_id)
    for match_uid, filename in _IMAGE_REF_RE.findall(text):
        if match_uid == uid_str:
            out.add(filename)


async def collect_referenced_user_images(db: AsyncSession, user_id: int) -> set[str]:
    """Return all uploaded image filenames currently referenced in DB for ``user_id``."""
    referenced: set[str] = set()
    pattern = f"%uploads/images/{int(user_id)}/%"

    # 1. Chat messages (attachments JSON and markdown body)
    msg_rows = (
        await db.execute(
            select(ChatMessage.image_data, ChatMessage.content)
            .join(ChatConversation, ChatMessage.conversation_id == ChatConversation.id)
            .where(
                ChatConversation.user_id == user_id,
                or_(
                    ChatMessage.image_data.like(pattern),
                    ChatMessage.content.like(pattern),
                ),
            )
        )
    ).all()
    for img_data, content in msg_rows:
        _extract_filenames_for_user(img_data, user_id, referenced)
        _extract_filenames_for_user(content, user_id, referenced)

    # 2. Side threads
    side_rows = (
        await db.execute(
            select(ChatSideThread.messages_json, ChatSideThread.source_excerpt).where(
                ChatSideThread.user_id == user_id,
                or_(
                    cast(ChatSideThread.messages_json, Text).like(pattern),
                    ChatSideThread.source_excerpt.like(pattern),
                ),
            )
        )
    ).all()
    for msgs_json, excerpt in side_rows:
        _extract_filenames_for_user(msgs_json, user_id, referenced)
        _extract_filenames_for_user(excerpt, user_id, referenced)

    # 3. Chat UI blocks
    block_rows = (
        await db.scalars(
            select(ChatUIBlock.payload).where(
                ChatUIBlock.user_id == user_id,
                cast(ChatUIBlock.payload, Text).like(pattern),
            )
        )
    ).all()
    for payload in block_rows:
        _extract_filenames_for_user(payload, user_id, referenced)

    # 4. Notes
    note_rows = (
        await db.scalars(
            select(Note.content).where(
                Note.user_id == user_id,
                Note.content.like(pattern),
            )
        )
    ).all()
    for content in note_rows:
        _extract_filenames_for_user(content, user_id, referenced)

    # 5. Materials & Chapters
    mat_rows = (
        await db.execute(
            select(Material.content, Material.file_path).where(
                Material.user_id == user_id,
                or_(
                    Material.content.like(pattern),
                    Material.file_path.like(pattern),
                ),
            )
        )
    ).all()
    for content, file_path in mat_rows:
        _extract_filenames_for_user(content, user_id, referenced)
        _extract_filenames_for_user(file_path, user_id, referenced)

    ch_rows = (
        await db.scalars(
            select(Chapter.content)
            .join(Material, Chapter.material_id == Material.id)
            .where(
                Material.user_id == user_id,
                Chapter.content.like(pattern),
            )
        )
    ).all()
    for content in ch_rows:
        _extract_filenames_for_user(content, user_id, referenced)

    # 6. Questions
    q_rows = (
        await db.execute(
            select(Question.content, Question.answer, Question.explanation).where(
                Question.user_id == user_id,
                or_(
                    Question.content.like(pattern),
                    Question.answer.like(pattern),
                    Question.explanation.like(pattern),
                ),
            )
        )
    ).all()
    for q_content, q_answer, q_expl in q_rows:
        _extract_filenames_for_user(q_content, user_id, referenced)
        _extract_filenames_for_user(q_answer, user_id, referenced)
        _extract_filenames_for_user(q_expl, user_id, referenced)

    # 7. Anki cards
    card_rows = (
        await db.execute(
            select(AnkiCard.front, AnkiCard.back, AnkiCard.note).where(
                AnkiCard.user_id == user_id,
                or_(
                    AnkiCard.front.like(pattern),
                    AnkiCard.back.like(pattern),
                    AnkiCard.note.like(pattern),
                ),
            )
        )
    ).all()
    for front, back, card_note in card_rows:
        _extract_filenames_for_user(front, user_id, referenced)
        _extract_filenames_for_user(back, user_id, referenced)
        _extract_filenames_for_user(card_note, user_id, referenced)

    # 8. Coach orb avatar & custom persona cards
    pref_rows = (
        await db.scalars(
            select(CoachPreference.orb_avatar_url).where(
                CoachPreference.user_id == user_id,
                CoachPreference.orb_avatar_url.is_not(None),
            )
        )
    ).all()
    for avatar_url in pref_rows:
        _extract_filenames_for_user(avatar_url, user_id, referenced)

    persona_rows = (
        await db.scalars(
            select(CoachPersona.card).where(
                CoachPersona.user_id == user_id,
                cast(CoachPersona.card, Text).like(pattern),
            )
        )
    ).all()
    for card in persona_rows:
        _extract_filenames_for_user(card, user_id, referenced)

    # 9. User memories (defensive guard if a memory recorded an image link)
    mem_rows = (
        await db.scalars(
            select(UserMemory.memory_value).where(
                UserMemory.user_id == user_id,
                UserMemory.memory_value.like(pattern),
            )
        )
    ).all()
    for mem_val in mem_rows:
        _extract_filenames_for_user(mem_val, user_id, referenced)

    return referenced


async def cleanup_orphan_uploaded_images(
    session_factory,
    *,
    min_age_days: int = DEFAULT_MIN_AGE_DAYS,
    max_delete: int = DEFAULT_MAX_DELETE_PER_CYCLE,
    now_ts: float | None = None,
    images_root: Path | None = None,
) -> dict[str, int]:
    """Scan ``uploads/images/{user_id}/`` and reclaim stale unreferenced images."""
    stats = {
        "users_scanned": 0,
        "stale_tmp_deleted": 0,
        "orphans_deleted": 0,
        "kept_referenced": 0,
        "kept_recent_or_bg": 0,
        "errors": 0,
    }
    root = (images_root or get_images_dir()).resolve()
    if not root.exists() or not root.is_dir():
        return stats

    current_ts = float(now_ts if now_ts is not None else time.time())
    cutoff_ts = current_ts - max(1, int(min_age_days)) * 86400
    tmp_cutoff_ts = current_ts - DEFAULT_STALE_TMP_AGE_SECONDS
    remaining_budget = max(1, int(max_delete))

    try:
        user_dirs = sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        stats["errors"] += 1
        return stats

    for user_dir in user_dirs:
        if remaining_budget <= 0:
            break
        if user_dir.is_symlink() or not user_dir.is_dir() or not user_dir.name.isdigit():
            continue
        user_id = int(user_dir.name)
        if user_id <= 0:
            continue

        candidates: list[Path] = []
        try:
            for entry in user_dir.iterdir():
                if entry.is_symlink() or not entry.is_file():
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                name = entry.name
                if name.startswith(".upload-") and name.endswith(".tmp"):
                    if st.st_mtime <= tmp_cutoff_ts and remaining_budget > 0:
                        try:
                            entry.unlink(missing_ok=True)
                            stats["stale_tmp_deleted"] += 1
                            remaining_budget -= 1
                        except OSError:
                            stats["errors"] += 1
                    continue
                if name.startswith(".") or name.startswith(BACKGROUND_IMAGE_PREFIX):
                    stats["kept_recent_or_bg"] += 1
                    continue
                if st.st_mtime > cutoff_ts:
                    stats["kept_recent_or_bg"] += 1
                    continue
                candidates.append(entry)
        except OSError:
            stats["errors"] += 1
            continue

        if not candidates:
            continue

        stats["users_scanned"] += 1
        try:
            async with session_factory() as db:
                referenced = await collect_referenced_user_images(db, user_id)
                await db.rollback()
        except Exception as exc:
            stats["errors"] += 1
            logger.warning(
                "Orphan image GC aborted for user_id=%s: %s",
                user_id,
                safe_exception_summary(exc),
            )
            continue

        for candidate in candidates:
            if remaining_budget <= 0:
                break
            if candidate.name in referenced:
                stats["kept_referenced"] += 1
                continue
            try:
                # Re-check mtime immediately before unlink in case the file was touched concurrently.
                if candidate.stat().st_mtime > cutoff_ts:
                    stats["kept_recent_or_bg"] += 1
                    continue
                candidate.unlink(missing_ok=True)
                stats["orphans_deleted"] += 1
                remaining_budget -= 1
            except OSError:
                stats["errors"] += 1

    return stats


async def run_upload_image_gc_scheduler(
    session_factory,
    *,
    interval_seconds: float = DEFAULT_GC_INTERVAL_SECONDS,
    startup_grace_seconds: float = DEFAULT_STARTUP_GRACE_SECONDS,
) -> None:
    """Low-frequency background loop reclaiming orphaned uploaded images daily."""
    if startup_grace_seconds > 0:
        await asyncio.sleep(startup_grace_seconds)
    sleep_interval = max(300.0, float(interval_seconds))
    while True:
        try:
            stats = await cleanup_orphan_uploaded_images(session_factory)
            if stats["orphans_deleted"] or stats["stale_tmp_deleted"]:
                logger.info(
                    "Orphan image GC finished users=%s orphans_deleted=%s tmp_deleted=%s kept_ref=%s",
                    stats["users_scanned"],
                    stats["orphans_deleted"],
                    stats["stale_tmp_deleted"],
                    stats["kept_referenced"],
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Orphan image GC cycle failed: %s", safe_exception_summary(exc))
        await asyncio.sleep(sleep_interval)
