"""Shared, immutable presets and account-owned coach voice cards."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.sql import func

from app.database import Base


class CoachPersona(Base):
    __tablename__ = "coach_personas"
    __table_args__ = (
        CheckConstraint("source IN ('preset', 'imported', 'custom')", name="ck_coach_persona_source"),
        CheckConstraint("status IN ('active', 'rejected')", name="ck_coach_persona_status"),
        CheckConstraint(
            "(source = 'preset' AND user_id IS NULL) OR "
            "(source IN ('imported', 'custom') AND user_id IS NOT NULL)",
            name="ck_coach_persona_owner"),
    )

    id = Column(String(40), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(100), nullable=False)
    source = Column(String(20), nullable=False)
    card = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
