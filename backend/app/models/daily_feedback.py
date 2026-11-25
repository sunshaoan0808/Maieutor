"""Persistent display acknowledgement, separate from completion business events."""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class DayCompletionAck(Base):
    __tablename__ = "day_completion_acks"
    __table_args__ = (UniqueConstraint("user_id", "local_day", name="uq_day_completion_ack_user_day"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    local_day = Column(Date, nullable=False)
    claimed_at = Column(DateTime, nullable=False, server_default=func.now())
