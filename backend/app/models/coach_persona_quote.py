"""Per-user, per-persona cold quote bank retrieved on demand (never bloats base prompt)."""
from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.sql import func

from app.database import Base


class CoachPersonaQuote(Base):
    """Account-owned inspirational/role quotes scoped to one coach persona."""

    __tablename__ = "coach_persona_quotes"
    __table_args__ = (
        Index("ix_coach_persona_quotes_owner_persona_scene", "user_id", "persona_id", "scene"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    persona_id = Column(String(40), ForeignKey("coach_personas.id", ondelete="CASCADE"), nullable=False, index=True)
    content = Column(Text, nullable=False)
    source = Column(String(120), nullable=True)
    scene = Column(String(32), nullable=False, default="general", server_default="general")
    origin = Column(String(20), nullable=False, default="custom", server_default="custom")
    use_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
