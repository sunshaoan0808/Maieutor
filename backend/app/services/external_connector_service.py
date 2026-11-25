"""First-party connector and receipt operations. The caller owns commits."""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.external_connector import ConnectorConnection, ExternalEventInbox
from app.models.user import User
from app.schemas.external_connector import (
    FOCUS_WRITE_CAPABILITY, ConnectionCreate, ConnectionPage, ConnectionPatch, ConnectionView,
    EventCreate, EventReceipt, EventSubmission,
)
from app.utils.dialect import conflict_insert, dialect_name, is_postgresql
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db

_MAX_EVENT_AGE = timedelta(days=30)
_MAX_FUTURE_SKEW = timedelta(minutes=5)
_RECEIPT_WINDOW = timedelta(minutes=1)
RECEIPTS_PER_MINUTE = 60
_EVENT_IDENTITY = ("user_id", "connection_id", "external_event_id")
_PUBLIC_RECEIPT_ERRORS = {"failed": "EVENT_PROCESSING_FAILED", "quarantined": "EVENT_QUARANTINED"}


def error(status: int, code: str, message: str, *, headers: dict[str, str] | None = None) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message}, headers=headers)


async def get_connection(
    db: AsyncSession, user_id: int, connection_id: str, *, for_update: bool = False,
) -> ConnectorConnection:
    owned = (
        ConnectorConnection.user_id == user_id,
        ConnectorConnection.id == connection_id,
    )
    stmt = select(ConnectorConnection).where(*owned)
    if for_update:
        if dialect_name(db) == "sqlite":
            # Reserve SQLite's writer before reading consent, like other locked
            # updates in this codebase. The reservation leaves updated_at intact.
            await db.execute(
                update(ConnectorConnection).where(*owned)
                .values(updated_at=ConnectorConnection.updated_at)
                .execution_options(synchronize_session=False)
            )
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    connection = await db.scalar(stmt)
    if connection is None:
        raise error(404, "CONNECTOR_NOT_FOUND", "连接不存在")
    return connection


async def list_connections(
    db: AsyncSession, user_id: int, *, limit: int, after: str | None,
) -> ConnectionPage:
    stmt = select(ConnectorConnection).where(ConnectorConnection.user_id == user_id)
    if after is not None:
        stmt = stmt.where(ConnectorConnection.id > after)
    rows = (await db.scalars(stmt.order_by(ConnectorConnection.id).limit(limit + 1))).all()
    return ConnectionPage(
        connections=[ConnectionView.model_validate(row) for row in rows[:limit]],
        next_cursor=rows[limit - 1].id if len(rows) > limit else None,
    )


async def create_connection(db: AsyncSession, user_id: int, payload: ConnectionCreate) -> ConnectionView:
    connection = ConnectorConnection(
        user_id=user_id, provider_type=payload.provider_type, display_name=payload.display_name,
        source_identity_hash=secrets.token_hex(32),
        allowed_capabilities=[FOCUS_WRITE_CAPABILITY] if payload.confirm_focus_ingest else [],
    )
    db.add(connection)
    await db.flush()
    return ConnectionView.model_validate(connection)


async def patch_connection(
    db: AsyncSession, user_id: int, connection_id: str, payload: ConnectionPatch,
) -> ConnectionView:
    connection = await get_connection(db, user_id, connection_id, for_update=True)
    if connection.provider_type == "obsidian_server":
        raise error(403, "CAPABILITY_DENIED", "请通过 Vault 同步管理此授权")
    if connection.consent_revision != payload.expected_consent_revision:
        raise error(409, "CONNECTOR_REVISION_CONFLICT", "连接已更新，请重新读取后再修改")

    if connection.status in {"revoked", "expired"}:
        if payload.status == "paused" or (payload.confirm_focus_ingest and payload.status != "active"):
            raise error(403, "CONNECTOR_DISABLED", "连接需要重新启用并授权")
        if payload.status == "active":
            if not payload.confirm_focus_ingest:
                raise error(403, "CAPABILITY_DENIED", "恢复连接需要重新确认事件接收权限")
            # Older versions could leave pending receipts on a revoked connection.
            await _revoke_pending_receipts(db, user_id, connection_id)

    if payload.display_name is not None:
        connection.display_name = payload.display_name
    if payload.status is not None:
        connection.status = payload.status
        if payload.status == "active":
            connection.revoked_at = None
    if payload.confirm_focus_ingest:
        capabilities = connection.allowed_capabilities
        if not isinstance(capabilities, list):
            capabilities = []
        if FOCUS_WRITE_CAPABILITY not in capabilities:
            connection.allowed_capabilities = [*capabilities, FOCUS_WRITE_CAPABILITY]
    if db.is_modified(connection):
        connection.consent_revision += 1
        connection.updated_at = utc_now_db()
    return ConnectionView.model_validate(connection)


async def revoke_connection(db: AsyncSession, user_id: int, connection_id: str) -> None:
    connection = await get_connection(db, user_id, connection_id, for_update=True)
    if connection.status != "revoked":
        now = utc_now_db()
        connection.status = "revoked"
        connection.allowed_capabilities = []
        connection.consent_revision += 1
        connection.revoked_at = connection.updated_at = now
    await _revoke_pending_receipts(db, user_id, connection_id)


async def _revoke_pending_receipts(db: AsyncSession, user_id: int, connection_id: str) -> None:
    inbox = ExternalEventInbox
    await db.execute(
        update(inbox)
        .where(
            inbox.user_id == user_id, inbox.connection_id == connection_id,
            or_(
                inbox.status.in_(("accepted", "processing")),
                and_(inbox.status == "failed", inbox.next_retry_at.is_not(None)),
            ),
        )
        .values(
            status="revoked", lease_token=None, lease_expires_at=None,
            next_retry_at=None, last_error_code="CONNECTION_REVOKED",
        )
        .execution_options(synchronize_session=False)
    )


def _receipt_view(receipt: ExternalEventInbox) -> EventReceipt:
    return EventReceipt(
        receipt_id=receipt.id, status=receipt.status, occurred_at=receipt.occurred_at,
        received_at=receipt.received_at, processed_at=receipt.processed_at,
        error_code=_PUBLIC_RECEIPT_ERRORS.get(receipt.status),
    )


async def get_receipt(
    db: AsyncSession, user_id: int, connection_id: str, receipt_id: str,
) -> EventReceipt:
    receipt = await db.scalar(select(ExternalEventInbox).where(
        ExternalEventInbox.user_id == user_id, ExternalEventInbox.connection_id == connection_id,
        ExternalEventInbox.id == receipt_id,
    ))
    if receipt is None:
        raise error(404, "RECEIPT_NOT_FOUND", "收据不存在")
    return _receipt_view(receipt)


def has_focus_ingest_capability(connection: ConnectorConnection) -> bool:
    capabilities = connection.allowed_capabilities
    return isinstance(capabilities, list) and FOCUS_WRITE_CAPABILITY in capabilities


def event_payload_fingerprint(
    *, schema_version: int, event_kind: str, occurred_at: datetime, data: dict,
) -> str:
    canonical = json.dumps(
        {
            "schema_version": schema_version, "event_kind": event_kind,
            "occurred_at": to_utc_iso(occurred_at), "data": data,
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def submit_event(
    db: AsyncSession, user_id: int, connection_id: str, payload: EventCreate,
) -> EventSubmission:
    owner = select(User.is_active).where(User.id == user_id)
    postgres = is_postgresql(db)
    # Serialize the rolling account quota before taking a connection lock.
    # SQLite's connection write already serializes coexisting writers.
    if postgres and not await db.scalar(owner.with_for_update(key_share=True)):
        raise error(401, "UNAUTHENTICATED", "账户不可用")
    connection = await get_connection(db, user_id, connection_id, for_update=True)
    if not postgres and not await db.scalar(owner):
        raise error(401, "UNAUTHENTICATED", "账户不可用")
    if connection.status != "active":
        raise error(403, "CONNECTOR_DISABLED", "连接已停用")
    if not has_focus_ingest_capability(connection):
        raise error(403, "CAPABILITY_DENIED", "连接尚未授权接收专注事件")

    received_at = utc_now_db()
    occurred_at = to_db_utc(payload.occurred_at)
    safe_payload = payload.data.model_dump(exclude_none=True)
    payload_hash = event_payload_fingerprint(
        schema_version=payload.schema_version, event_kind=payload.event_kind,
        occurred_at=occurred_at, data=safe_payload,
    )
    receipt = await db.scalar(
        conflict_insert(db, ExternalEventInbox)
        .values(
            user_id=user_id, connection_id=connection_id, external_event_id=payload.external_event_id,
            schema_version=payload.schema_version, event_kind=payload.event_kind,
            payload_hash=payload_hash, safe_payload=safe_payload, occurred_at=occurred_at, received_at=received_at,
        )
        .on_conflict_do_nothing(index_elements=_EVENT_IDENTITY)
        .returning(ExternalEventInbox)
    )
    scope = (
        ExternalEventInbox.user_id == user_id, ExternalEventInbox.connection_id == connection_id,
    )
    if receipt is None:
        existing = await db.scalar(select(ExternalEventInbox).where(
            *scope, ExternalEventInbox.external_event_id == payload.external_event_id,
        ))
        if existing is None:
            raise error(503, "EVENT_PROCESSING_UNAVAILABLE", "暂时无法接收事件，请重试")
        if existing.payload_hash != payload_hash:
            raise error(409, "EVENT_ID_CONFLICT", "该事件 ID 已用于不同内容")
        return EventSubmission(code="EVENT_DUPLICATE", **_receipt_view(existing).model_dump())

    if not received_at - _MAX_EVENT_AGE <= occurred_at <= received_at + _MAX_FUTURE_SKEW:
        raise error(422, "EVENT_INVALID", "事件时间超出接收范围")
    # Count the reserved row. Rolling back a rejected admission frees its slot
    # while a duplicate returned above never uses another slot.
    inbox = ExternalEventInbox
    counts = await db.execute(
        select(func.count(), func.count().filter(inbox.connection_id == connection_id))
        .where(inbox.user_id == user_id, inbox.received_at >= received_at - _RECEIPT_WINDOW)
    )
    account_count, connection_count = counts.one()
    if connection_count > RECEIPTS_PER_MINUTE or account_count > settings.EXTERNAL_CONNECTOR_USER_RATE_PER_MINUTE:
        raise error(429, "RATE_LIMITED", "事件接收过于频繁", headers={"Retry-After": "60"})
    return EventSubmission(code="EVENT_ACCEPTED", **_receipt_view(receipt).model_dump())
