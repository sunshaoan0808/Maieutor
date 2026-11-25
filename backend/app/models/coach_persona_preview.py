"""Metadata-only, per-account daily preview budgets; no card text is persisted."""
from sqlalchemy import Column, Date, ForeignKey, Integer, String, CheckConstraint
from app.database import Base

class CoachPersonaPreviewUsage(Base):
    __tablename__ = "coach_persona_preview_usage"
    __table_args__ = (CheckConstraint("calls >= 0", name="ck_persona_preview_calls"),)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    local_date = Column(Date, primary_key=True)
    fingerprint = Column(String(64), primary_key=True)
    calls = Column(Integer, nullable=False, default=0)
