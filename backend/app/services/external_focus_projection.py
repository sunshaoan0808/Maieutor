"""Project an authorized external focus receipt into the existing learning ledger."""
from __future__ import annotations

import hashlib

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external_connector import ExternalEventInbox
from app.models.learning_event import EventCategory
from app.models.user import User
from app.schemas.external_connector import FocusCompletedData
from app.services.external_connector_service import (
    event_payload_fingerprint, get_connection, has_focus_ingest_capability,
)
from app.services.external_inbox_queue import ExternalReceiptClaim, receipt_lease_matches
from app.services.learning_event_service import CanonicalEventType, record_learning_event
from app.utils.dialect import is_postgresql
from app.utils.utc import utc_now_db

INBOX_METADATA_KEY = "external_event_inbox_id"


class ExternalLeaseLost(RuntimeError):
    """Roll back a projection whose lease expired before completion."""


def _validated_focus_data(receipt: ExternalEventInbox) -> FocusCompletedData | None:
    if receipt.schema_version != 1 or receipt.event_kind != "behavior.focus_completed":
        return None
    try:
        data = FocusCompletedData.model_validate(receipt.safe_payload)
    except ValidationError:
        return None
    fingerprint = event_payload_fingerprint(
        schema_version=receipt.schema_version, event_kind=receipt.event_kind,
        occurred_at=receipt.occurred_at, data=data.model_dump(exclude_none=True),
    )
    return data if fingerprint == receipt.payload_hash else None


async def project_external_focus_receipt(db: AsyncSession, claim: ExternalReceiptClaim) -> str:
    """Project a current lease. The caller commits or rolls back all writes."""
    owner = select(User.is_active).where(User.id == claim.user_id)
    postgres = is_postgresql(db)
    active = await db.scalar(owner.with_for_update(read=True)) if postgres else None
    try:
        connection = await get_connection(db, claim.user_id, claim.connection_id, for_update=True)
    except HTTPException as exc:
        if exc.status_code == 404:
            return "fenced"
        raise

    # SQLite has a real outer write transaction before record_learning_event
    # uses a savepoint, and before reading the owner's current authorization.
    if not postgres:
        active = await db.scalar(owner)
    receipt = await db.scalar(
        select(ExternalEventInbox).where(receipt_lease_matches(claim))
        .with_for_update().execution_options(populate_existing=True)
    )
    now = utc_now_db()
    if receipt is None or receipt.lease_expires_at is None or receipt.lease_expires_at <= now:
        return "fenced"

    if not active or connection.status in {"revoked", "expired"} or not has_focus_ingest_capability(connection):
        receipt.status = "revoked"
        receipt.last_error_code = "ACCOUNT_INACTIVE" if not active else "CONNECTION_REVOKED"
        outcome = "revoked"
    elif connection.status == "paused":
        receipt.status = "accepted"
        receipt.retry_count -= 1
        receipt.last_error_code = None
        outcome = "paused"
    else:
        outcome = await _project_focus(db, receipt)
    receipt.lease_token = receipt.lease_expires_at = receipt.next_retry_at = None
    return outcome


async def _project_focus(db: AsyncSession, receipt: ExternalEventInbox) -> str:
    data = _validated_focus_data(receipt)
    if data is None:
        receipt.status = "quarantined"
        receipt.last_error_code = "EVENT_INVALID"
        return "quarantined"

    identity = f"{receipt.user_id}|{receipt.connection_id}|{receipt.external_event_id}"
    dedupe_key = "ext:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
    event = await record_learning_event(
        db, receipt.user_id, CanonicalEventType.EXTERNAL_FOCUS_COMPLETED,
        source="external_connector", event_category=EventCategory.STUDY,
        payload={"duration_seconds": data.duration_seconds}, duration=data.duration_seconds,
        occurred_at=receipt.occurred_at, dedupe_key=dedupe_key,
        metadata={INBOX_METADATA_KEY: receipt.id},
    )
    if event["user_id"] != receipt.user_id or event["metadata"].get(INBOX_METADATA_KEY) != receipt.id:
        raise RuntimeError("External focus receipt does not match its learning event")
    completed_at = utc_now_db()
    if completed_at >= receipt.lease_expires_at:
        raise ExternalLeaseLost
    receipt.status = "processed"
    receipt.processed_at = completed_at
    receipt.last_error_code = None
    return "processed"
