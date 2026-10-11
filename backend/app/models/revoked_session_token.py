"""Persistently revoked access-token IDs for per-device sign-out."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Index

from app.database import Base


class RevokedSessionToken(Base):
    __tablename__ = "revoked_session_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    jti = Column(String(64), nullable=False, unique=True)
    expires_at = Column(DateTime, nullable=False)
    __table_args__ = (Index("ix_revoked_sessions_expires_at", "expires_at"),)
