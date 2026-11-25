"""Durable, account-owned Vault schedule and worker lease."""
from sqlalchemy import JSON, CheckConstraint, Column, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, text

from app.database import Base


class ObsidianSyncSchedule(Base):
    __tablename__ = "obsidian_sync_schedules"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "connection_id"], ["connector_connections.user_id", "connector_connections.id"],
            name="fk_obsidian_schedule_owner_connection", ondelete="CASCADE",
        ),
        CheckConstraint("interval_minutes IN (30, 60)", name="ck_obsidian_schedule_interval"),
        CheckConstraint(
            "(lease_token IS NULL AND lease_until IS NULL) OR (lease_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="ck_obsidian_schedule_lease",
        ),
        CheckConstraint(
            "last_error_code IN ('vault_unavailable', 'partial_scan', 'sync_failed')",
            name="ck_obsidian_schedule_error",
        ),
        Index("ix_obsidian_schedule_due", "next_run_at", "connection_id"),
        Index("ix_obsidian_schedule_owner", "user_id"),
    )

    connection_id = Column(String(36), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    vault_ref = Column(String(512), nullable=False)
    interval_minutes = Column(Integer, nullable=False, server_default=text("60"))
    next_run_at = Column(DateTime, nullable=False)
    last_attempt_at = Column(DateTime)
    last_success_at = Column(DateTime)
    lease_token = Column(String(36))
    lease_until = Column(DateTime)
    last_summary = Column(JSON(none_as_null=True))
    last_error_code = Column(String(24))
