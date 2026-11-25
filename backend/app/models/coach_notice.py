"""Server-side display lease for the seven-day dependency reminder."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer
from app.database import Base

class CoachNoticeState(Base):
    __tablename__ = "coach_notice_states"
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    dependency_ack_at = Column(DateTime, nullable=False)
