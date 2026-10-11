"""In-app notifications behind the bell: everything Maieutor told the user on its own, kept for 30 days."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint

from app.database import Base


class UserNotification(Base):
    """One notification. ``dedupe_key`` makes every producer idempotent per user."""

    __tablename__ = "user_notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_user_notifications_dedupe"),
        CheckConstraint("priority IN ('normal', 'high')", name="ck_user_notifications_priority"),
        Index("ix_user_notifications_user_created", "user_id", "created_at"),
        Index("ix_user_notifications_user_read", "user_id", "read_at"),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(32), nullable=False)
    # Only 'high' may interrupt with a popup; everything else waits in the bell.
    priority = Column(String(10), nullable=False)
    title = Column(String(200), nullable=False)
    body = Column(String(1000), nullable=False, default="")
    # In-app path the notification opens; never an external URL.
    route = Column(String(300))
    action_label = Column(String(40))
    # What the notification is about (e.g. a coach nudge id), so handling it elsewhere marks it read.
    source_type = Column(String(40))
    source_id = Column(String(64))
    dedupe_key = Column(String(160), nullable=False)
    created_at = Column(DateTime, nullable=False)
    read_at = Column(DateTime)
