"""Durable previews for ordinary Agent actions (distinct from Kernel jobs)."""
from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import AgentActionConfirmation as Receipt
from app.models.goal import Goal
from app.services.user_today import user_today
from app.utils.utc import utc_now_db


class PreviewConflict(ValueError):
    pass


class PreviewNotFound(ValueError):
    pass


_TTL = timedelta(minutes=30)
_EXPIRED = "行动草案已过期或目标已变化，请刷新后重新预览"


def _scope(use_llm: bool) -> str:
    # Kernel jobs use hex IDs. Ordinary briefs have no AgentJob or worker lifecycle.
    return "brief:llm:" if use_llm else "brief:rules:"


def _owned(user_id: int, action_id: str):
    return select(Receipt).where(
        Receipt.user_id == user_id, Receipt.action_id == action_id,
        Receipt.job_id.startswith("brief:"),
    ).execution_options(populate_existing=True)


async def get_preview(db: AsyncSession, user_id: int, action_id: str, preview_id: str) -> Receipt:
    row = await db.scalar(_owned(user_id, action_id).where(Receipt.id == preview_id))
    if row is None:
        raise PreviewNotFound("未找到行动草案，请重新预览")
    return row


async def latest_suggestion(db: AsyncSession, user_id: int, action_id: str) -> Receipt | None:
    # An older client has no brief token. Reopening its preview must not call
    # the model again, or walk back to an older suggestion after preparation.
    return await db.scalar(_owned(user_id, action_id).where(
        Receipt.job_id.startswith(_scope(True)),
        Receipt.created_at >= utc_now_db() - _TTL,
    ).order_by(Receipt.created_at.desc()).limit(1))


async def legacy_preview(db: AsyncSession, user_id: int, action_id: str, use_llm: bool) -> Receipt | None:
    """An ID-only client must not accidentally confirm another tab's draft."""
    prepared = _owned(user_id, action_id).where(
        Receipt.job_id.startswith(_scope(use_llm)), Receipt.status != "suggested",
    ).order_by(Receipt.created_at.desc())
    latest = await db.scalar(prepared.limit(1))
    if latest is None:
        if use_llm or await db.scalar(_owned(user_id, action_id).limit(1)) is not None:
            raise PreviewConflict("请先预览这条行动再确认")
        return None  # Older rule-only clients may execute without a draft request.
    if latest.draft.get("planned_date") != (await user_today(db, user_id)).isoformat():
        raise PreviewConflict(_EXPIRED)
    # Expiry doesn't identify which tab sent a tokenless confirmation. Even
    # an expired, different preview for this day makes a new write ambiguous.
    same_day = await db.scalars(prepared.where(
        Receipt.id != latest.id,
        Receipt.draft["planned_date"].as_string() == latest.draft["planned_date"],
    ))
    for row in same_day:
        if row.draft != latest.draft:
            raise PreviewConflict("存在多个行动草案，请使用预览凭据确认")
    return latest


async def store_preview(
    db: AsyncSession, user_id: int, action: dict[str, Any], draft: dict[str, Any],
    *, use_llm: bool, suggested: bool = False,
) -> Receipt:
    if draft["operation"] == "create_task":
        goal_id = draft["goal_id"]
        if type(goal_id) is not int or not 0 < goal_id <= 2**31 - 1:
            raise PreviewConflict(_EXPIRED)
        goal = (await db.execute(select(Goal.title, Goal.sync_version).where(
            Goal.id == goal_id, Goal.user_id == user_id, Goal.status == "active",
        ))).one_or_none()
        if goal is None:
            raise PreviewConflict(_EXPIRED)
        draft = {**draft, "goal_title": goal.title, "goal_version": goal.sync_version}

    # Repeated reads of the same advice (e.g. Today) share one receipt.
    now = utc_now_db()
    scope = _scope(use_llm)
    existing = await db.scalar(_owned(user_id, action["id"]).where(
        Receipt.job_id.startswith(scope), Receipt.created_at >= now - _TTL,
        Receipt.status.in_(("suggested", "prepared", "completed")),
    ).order_by(Receipt.created_at.desc()).limit(1))
    if existing is not None and existing.draft == draft and existing.action_snapshot == action:
        return existing

    row = Receipt(
        id=uuid4().hex, user_id=user_id, job_id=scope + uuid4().hex[:20],
        action_id=action["id"], action_snapshot=action, draft=draft,
        status="suggested" if suggested else "prepared", created_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def validate_preview(db: AsyncSession, row: Receipt) -> None:
    draft = row.draft
    if (row.created_at is None or row.created_at < utc_now_db() - _TTL
            or draft.get("planned_date") != (await user_today(db, row.user_id)).isoformat()
            or row.action_snapshot.get("id") != row.action_id
            or draft.get("operation") not in {"create_task", "navigate"}):
        raise PreviewConflict(_EXPIRED)
    if draft["operation"] == "create_task":
        goal = await db.scalar(select(Goal.id).where(
            Goal.id == draft["goal_id"], Goal.user_id == row.user_id, Goal.status == "active",
            Goal.sync_version == draft["goal_version"], Goal.title == draft["goal_title"],
        ).with_for_update())
        if goal is None:
            raise PreviewConflict(_EXPIRED)
