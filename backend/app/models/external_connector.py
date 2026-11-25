"""Account-owned external connections and durable event receipts."""
from uuid import uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)

from app.database import Base
from app.utils.utc import utc_now_db


class ConnectorConnection(Base):
    """Stable identity and user consent for an external learning source."""

    __tablename__ = "connector_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "id", name="uq_connector_connection_owner_id"),
        UniqueConstraint(
            "user_id", "provider_type", "source_identity_hash",
            name="uq_connector_connection_user_source",
        ),
        CheckConstraint(
            "status IN ('active', 'paused', 'revoked', 'expired')",
            name="ck_connector_connection_status",
        ),
        CheckConstraint("consent_revision >= 1", name="ck_connector_connection_consent"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider_type = Column(String(32), nullable=False)
    source_identity_hash = Column(String(64), nullable=False)
    display_name = Column(String(100), nullable=False)
    status = Column(String(16), nullable=False, server_default="active")
    allowed_capabilities = Column(JSON(none_as_null=True), nullable=False, server_default=text("'[]'"))
    consent_revision = Column(Integer, nullable=False, server_default=text("1"))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=utc_now_db)
    revoked_at = Column(DateTime)


class ExternalEventInbox(Base):
    """Receipt and processing state for one event from one external connection."""

    __tablename__ = "external_event_inbox"
    __table_args__ = (
        # Retain receipts on revocation. Account erasure cascades via users.id.
        ForeignKeyConstraint(
            ["user_id", "connection_id"], ["connector_connections.user_id", "connector_connections.id"],
            name="fk_external_event_inbox_owner_connection",
        ),
        UniqueConstraint(
            "user_id", "connection_id", "external_event_id", name="uq_external_event_inbox_identity",
        ),
        CheckConstraint(
            "status IN ('accepted', 'processing', 'processed', 'failed', 'quarantined', 'revoked')",
            name="ck_external_event_inbox_status",
        ),
        CheckConstraint("schema_version >= 1", name="ck_external_event_inbox_schema_version"),
        CheckConstraint("retry_count >= 0", name="ck_external_event_inbox_retry_count"),
        CheckConstraint(
            "length(external_event_id) BETWEEN 1 AND 256", name="ck_external_event_inbox_event_id_length",
        ),
        # SQLite permits blobs in VARCHAR and length(text) stops at the first NUL.
        CheckConstraint(
            "typeof(external_event_id) = 'text' AND instr(external_event_id, char(0)) = 0",
            name="ck_external_event_inbox_sqlite_text_id",
        ).ddl_if(dialect="sqlite"),
        Index("ix_external_event_inbox_owner_connection_received", "user_id", "connection_id", "received_at"),
        Index("ix_external_event_inbox_owner_received", "user_id", "received_at"),
        Index("ix_external_event_inbox_due", "status", "next_retry_at", "lease_expires_at", "received_at", "id"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid4()))
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    connection_id = Column(String(36), nullable=False)
    # PostgreSQL VARCHAR(n) can trim excess trailing spaces before a CHECK sees them.
    external_event_id = Column(String(256).with_variant(String(), "postgresql"), nullable=False)
    schema_version = Column(Integer, nullable=False, server_default=text("1"))
    event_kind = Column(String(64), nullable=False)
    payload_hash = Column(String(64), nullable=False)
    safe_payload = Column(JSON(none_as_null=True))
    payload_ref = Column(String(512))
    occurred_at = Column(DateTime, nullable=False)
    received_at = Column(DateTime, nullable=False, server_default=func.now())
    processed_at = Column(DateTime)
    status = Column(String(16), nullable=False, server_default="accepted")
    lease_token = Column(String(64))
    lease_expires_at = Column(DateTime)
    retry_count = Column(Integer, nullable=False, server_default=text("0"))
    next_retry_at = Column(DateTime)
    last_error_code = Column(String(64))
