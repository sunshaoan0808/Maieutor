"""Durable claims, retry state and aggregate metrics for connector receipts."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external_connector import ConnectorConnection, ExternalEventInbox
from app.utils.dialect import is_postgresql
from app.utils.utc import utc_now_db


@dataclass(frozen=True)
class ExternalReceiptClaim:
    receipt_id: str
    user_id: int
    connection_id: str
    lease_token: str | None
    attempt: int


def _expired_lease(now: datetime):
    inbox = ExternalEventInbox
    return and_(
        inbox.status == "processing",
        or_(inbox.lease_expires_at.is_(None), inbox.lease_expires_at <= now),
    )


def _due_receipt(now: datetime):
    inbox = ExternalEventInbox
    return or_(
        inbox.status == "accepted",
        and_(inbox.status == "failed", inbox.next_retry_at <= now),
        _expired_lease(now),
    )


def _inbox_connection():
    return and_(
        ConnectorConnection.user_id == ExternalEventInbox.user_id,
        ConnectorConnection.id == ExternalEventInbox.connection_id,
    )


async def claim_next_external_receipt(
    db: AsyncSession, *, lease_seconds: int, max_attempts: int,
) -> ExternalReceiptClaim | None:
    """Reserve one due row, or dead-letter a row with an exhausted attempt budget."""
    inbox = ExternalEventInbox
    now = utc_now_db()
    due = _due_receipt(now)
    candidate = (
        select(inbox.id)
        .join(ConnectorConnection, _inbox_connection())
        .where(due, ConnectorConnection.status != "paused")
        .order_by(inbox.received_at, inbox.id)
        .limit(1)
        .correlate(None)
    )
    if is_postgresql(db):
        candidate = candidate.with_for_update(of=inbox, skip_locked=True)
    # On SQLite this single DML statement reserves the writer before it
    # selects a candidate. Neither database makes a claim visible pre-commit.
    exhausted = inbox.retry_count >= max_attempts
    result = await db.execute(
        update(inbox)
        .where(inbox.id == candidate.scalar_subquery(), due)
        .values(
            status=case((exhausted, "failed"), else_="processing"),
            lease_token=case((exhausted, None), else_=uuid4().hex),
            lease_expires_at=case((exhausted, None), else_=now + timedelta(seconds=lease_seconds)),
            retry_count=case((exhausted, inbox.retry_count), else_=inbox.retry_count + 1),
            next_retry_at=None,
            last_error_code=case((exhausted, "PROJECTION_RETRY_EXHAUSTED"), else_=None),
        )
        .returning(inbox.id, inbox.user_id, inbox.connection_id, inbox.lease_token, inbox.retry_count)
        .execution_options(synchronize_session=False)
    )
    row = result.one_or_none()
    return ExternalReceiptClaim(*row) if row is not None else None


def receipt_lease_matches(claim: ExternalReceiptClaim):
    inbox = ExternalEventInbox
    return and_(
        inbox.id == claim.receipt_id,
        inbox.user_id == claim.user_id,
        inbox.connection_id == claim.connection_id,
        inbox.status == "processing",
        inbox.lease_token.is_not(None),
        inbox.lease_token == claim.lease_token,
    )


async def record_external_projection_failure(
    db: AsyncSession, claim: ExternalReceiptClaim, *, max_attempts: int, retry_base_seconds: int,
) -> str:
    """Schedule bounded retries only while this attempt still owns its lease."""
    now = utc_now_db()
    exhausted = claim.attempt >= max_attempts
    delay = min(300, retry_base_seconds * 2 ** min(8, claim.attempt - 1))
    receipt_id = await db.scalar(
        update(ExternalEventInbox)
        .where(receipt_lease_matches(claim), ExternalEventInbox.lease_expires_at > now)
        .values(
            status="failed", lease_token=None, lease_expires_at=None,
            next_retry_at=None if exhausted else now + timedelta(seconds=delay),
            last_error_code="PROJECTION_RETRY_EXHAUSTED" if exhausted else "PROJECTION_ERROR",
        )
        .returning(ExternalEventInbox.id)
        .execution_options(synchronize_session=False)
    )
    if receipt_id is None:
        return "fenced"
    return "dead_lettered" if exhausted else "retry_scheduled"


async def external_inbox_metrics(db: AsyncSession) -> dict[str, int]:
    """Read durable, aggregate-only metrics without touching receipt contents."""
    inbox = ExternalEventInbox
    now = utc_now_db()
    due = and_(_due_receipt(now), ConnectorConnection.status != "paused")
    counts = {
        "accepted": inbox.status == "accepted",
        "processing": inbox.status == "processing",
        "processed": inbox.status == "processed",
        "retry_scheduled": and_(inbox.status == "failed", inbox.next_retry_at.is_not(None)),
        "dead_lettered": and_(inbox.status == "failed", inbox.next_retry_at.is_(None)),
        "quarantined": inbox.status == "quarantined",
        "revoked": inbox.status == "revoked",
        "due": due,
        "expired_leases": _expired_lease(now),
    }
    result = await db.execute(
        select(
            *(func.count().filter(predicate).label(key) for key, predicate in counts.items()),
            func.min(inbox.received_at).filter(due).label("oldest_due_at"),
        )
        .select_from(inbox)
        .join(ConnectorConnection, _inbox_connection())
    )
    row = result.mappings().one()
    oldest = row["oldest_due_at"]
    return {
        **{key: row[key] for key in counts},
        "oldest_due_age_seconds": max(0, int((now - oldest).total_seconds())) if oldest else 0,
    }
