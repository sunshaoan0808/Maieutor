"""Transitions and owner-facing projection for tracked AI operations."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select, update

from app.config import settings
from app.models.ai_issue import AIIssue
from app.services.notification_service import mark_source_read, record_notification
from app.utils.ai_errors import AIFailure
from app.utils.utc import to_utc_iso, utc_now_db

DIGEST_OPERATION = "conversation_digest"
TITLE = "对话摘要生成失败"
NOTICE_SOURCE = "ai_issue"

INTERRUPTED = AIFailure(
    "digest_interrupted", "上一次对话摘要任务中断。",
    "请等待系统重试。若任务已暂停，可在 AI 设置中手动重试。", retryable=True,
)


def retry_limit(value: int | None = None) -> int:
    return max(1, min(10, settings.COACH_IDLE_DIGEST_MAX_ATTEMPTS if value is None else value))


def _serialize(issue: AIIssue) -> dict:
    return {
        "id": issue.id, "operation": issue.operation, "title": TITLE, "code": issue.code,
        "message": issue.message, "action": issue.action,
        "status": "paused" if issue.status == "paused" else "retrying",
        "attempts": issue.attempts, "max_attempts": issue.max_attempts,
        "retryable": issue.retryable,
        "next_retry_at": to_utc_iso(issue.next_retry_at) if issue.next_retry_at else None,
        "upstream_status": issue.upstream_status, "provider_name": issue.provider_name,
        "created_at": to_utc_iso(issue.created_at), "updated_at": to_utc_iso(issue.updated_at),
    }


async def list_ai_issues(db, user_id: int) -> dict:
    rows = (await db.scalars(select(AIIssue).where(
        AIIssue.user_id == user_id,
        AIIssue.status.in_(("retrying", "paused", "running")),
        AIIssue.code.is_not(None),
        AIIssue.dismissed_at.is_(None),
    ).order_by(AIIssue.updated_at.desc(), AIIssue.id.desc()))).all()
    return {"items": [_serialize(row) for row in rows], "retry_limit": retry_limit()}


async def _read_notice(db, issue: AIIssue) -> None:
    await mark_source_read(db, issue.user_id, source_type=NOTICE_SOURCE, source_id=str(issue.id))


async def record_failure(db, issue: AIIssue, failure: AIFailure, now: datetime, *, provider_name=None) -> None:
    issue.code = failure.code
    issue.message = failure.message
    issue.action = failure.action
    issue.retryable = failure.retryable
    issue.upstream_status = failure.upstream_status
    issue.upstream_code = failure.upstream_code
    if provider_name is not None:
        issue.provider_name = provider_name
    issue.updated_at = now
    issue.lease_expires_at = None
    issue.blocks_owner = issue.blocks_owner or failure.configuration
    if failure.retryable and issue.attempts < issue.max_attempts:
        issue.status = "retrying"
        issue.next_retry_at = now + timedelta(minutes=2 ** (issue.attempts - 1))
        return

    issue.status = "paused"
    issue.next_retry_at = None
    if failure.retryable:
        issue.action = "自动重试次数已用完。请在 AI 设置中测试连接，恢复后手动重试。"
    if issue.dismissed_at is None:
        await record_notification(
            db, issue.user_id, kind="coach", priority="high",
            title="对话摘要任务已暂停", body=f"{issue.message} {issue.action}",
            dedupe_key=f"ai_issue:{issue.id}", source_type=NOTICE_SOURCE,
            source_id=str(issue.id), refresh=True,
        )


async def resolve_issue(db, issue: AIIssue, now: datetime) -> None:
    had_notice = issue.code is not None
    issue.status = "resolved"
    issue.blocks_owner = False
    issue.next_retry_at = None
    issue.lease_expires_at = None
    issue.updated_at = now
    if had_notice:
        await _read_notice(db, issue)


async def change_issue_notice(db, user_id: int, issue_id: int, *, retry: bool) -> bool:
    if db.get_bind().dialect.name == "sqlite":
        # Acquire SQLite's write reservation before reading the mutable row.
        await db.execute(update(AIIssue).where(
            AIIssue.id == issue_id, AIIssue.user_id == user_id,
        ).values(id=AIIssue.id))
    issue = await db.scalar(select(AIIssue).where(
        AIIssue.id == issue_id, AIIssue.user_id == user_id, AIIssue.code.is_not(None),
    ).with_for_update())
    if issue is None:
        return False
    now = utc_now_db()
    if not retry:
        if issue.dismissed_at is None:
            issue.dismissed_at = now
            issue.updated_at = now
    elif issue.status in ("paused", "retrying") and (issue.attempts > 0 or issue.dismissed_at):
        issue.status = "retrying"
        issue.attempts = 0
        issue.max_attempts = retry_limit()
        issue.next_retry_at = now
        issue.dismissed_at = None
        issue.updated_at = now
    await _read_notice(db, issue)
    return True
