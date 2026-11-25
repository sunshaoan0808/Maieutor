"""In-app notifications behind the bell.

Producers call ``record_notification`` inside their own transaction; every function here only flushes.
A notification is stored once per ``dedupe_key`` (``refresh=True`` updates the stored one instead and marks it
unread again, for things that grow such as a synced chat). History is kept for 30 days.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import UserNotification
from app.utils.dialect import conflict_insert
from app.utils.utc import to_utc_iso, utc_now_db

RETENTION = timedelta(days=30)
KINDS = frozenset({"coach", "progress", "app_update", "chatgpt_sync", "memory", "analysis", "wrong_question", "account", "review"})
PRIORITIES = frozenset({"normal", "high"})
MAX_PAGE = 50
_REFRESHED = ("priority", "title", "body", "route", "action_label", "created_at", "read_at")


def _clip(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def internal_route(route: Any) -> str | None:
    """Keep only in-app paths; a notification must never send the user to another site."""
    value = str(route or "").strip()
    if not value.startswith("/") or value.startswith(("//", "/\\")) or len(value) > 300:
        return None
    return value


def notification_to_dict(row: UserNotification) -> dict[str, Any]:
    return {
        "id": row.id,
        "kind": row.kind,
        "priority": row.priority,
        "title": row.title,
        "body": row.body,
        "route": row.route,
        "action_label": row.action_label,
        # Lets the bell act on the thing itself, e.g. start a coach nudge's suggested action.
        "source_type": row.source_type,
        "source_id": row.source_id,
        "created_at": to_utc_iso(row.created_at),
        "read": row.read_at is not None,
    }


async def record_notification(
    db: AsyncSession,
    user_id: int,
    *,
    kind: str,
    title: str,
    dedupe_key: str,
    body: str = "",
    route: str | None = None,
    priority: str = "normal",
    action_label: str | None = None,
    source_type: str | None = None,
    source_id: str | None = None,
    refresh: bool = False,
) -> bool:
    """Store a notification once; returns whether a row was written (inserted, or refreshed with ``refresh``)."""
    if kind not in KINDS:
        raise ValueError(f"unknown notification kind {kind!r}")
    now = utc_now_db()
    values = {
        "user_id": int(user_id),
        "kind": kind,
        "priority": priority if priority in PRIORITIES else "normal",
        "title": _clip(title, 200) or kind,
        "body": _clip(body, 1000),
        "route": internal_route(route),
        "action_label": _clip(action_label, 40) or None,
        "source_type": _clip(source_type, 40) or None,
        "source_id": _clip(source_id, 64) or None,
        "dedupe_key": _clip(dedupe_key, 160),
        "created_at": now,
        "read_at": None,
    }
    statement = conflict_insert(db, UserNotification).values(**values)
    keys = ["user_id", "dedupe_key"]
    if refresh:
        statement = statement.on_conflict_do_update(index_elements=keys, set_={k: values[k] for k in _REFRESHED})
    else:
        statement = statement.on_conflict_do_nothing(index_elements=keys)
    written = (await db.execute(statement)).rowcount
    await db.execute(
        delete(UserNotification).where(UserNotification.user_id == int(user_id), UserNotification.created_at < now - RETENTION)
    )
    return bool(written)


def _live(user_id: int):
    return (UserNotification.user_id == int(user_id), UserNotification.created_at >= utc_now_db() - RETENTION)


async def unread_count(db: AsyncSession, user_id: int) -> int:
    return int(await db.scalar(
        select(func.count()).select_from(UserNotification).where(*_live(user_id), UserNotification.read_at.is_(None))
    ) or 0)


async def list_notifications(
    db: AsyncSession, user_id: int, *, limit: int = 20, offset: int = 0, unread_only: bool = False,
) -> dict[str, Any]:
    limit = max(1, min(int(limit), MAX_PAGE))
    query = select(UserNotification).where(*_live(user_id))
    if unread_only:
        query = query.where(UserNotification.read_at.is_(None))
    rows = (await db.scalars(
        query.order_by(UserNotification.created_at.desc(), UserNotification.id.desc()).offset(max(0, int(offset))).limit(limit + 1)
    )).all()
    return {
        "items": [notification_to_dict(row) for row in rows[:limit]],
        "has_more": len(rows) > limit,
        "unread_count": await unread_count(db, user_id),
    }


async def mark_read(db: AsyncSession, user_id: int, notification_id: int) -> bool:
    """Mark one of the user's notifications read; False when it is not theirs or no longer kept."""
    row = await db.scalar(select(UserNotification).where(*_live(user_id), UserNotification.id == int(notification_id)))
    if row is None:
        return False
    if row.read_at is None:
        row.read_at = utc_now_db()
        await db.flush()
    return True


async def mark_all_read(db: AsyncSession, user_id: int) -> int:
    result = await db.execute(
        update(UserNotification)
        .where(UserNotification.user_id == int(user_id), UserNotification.read_at.is_(None))
        .values(read_at=utc_now_db())
    )
    return int(result.rowcount or 0)


async def mark_source_read(db: AsyncSession, user_id: int, *, source_type: str, source_id: str) -> int:
    """The user dealt with the thing itself (e.g. answered a coach nudge), so its bell entry is read too."""
    result = await db.execute(
        update(UserNotification)
        .where(
            UserNotification.user_id == int(user_id),
            UserNotification.source_type == source_type,
            UserNotification.source_id == str(source_id),
            UserNotification.read_at.is_(None),
        )
        .values(read_at=utc_now_db())
    )
    return int(result.rowcount or 0)
