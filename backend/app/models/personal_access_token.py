"""User-scoped static bearer credentials for non-OAuth MCP clients."""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.database import Base


class PersonalAccessToken(Base):
    __tablename__ = "personal_access_tokens"
    __table_args__ = (UniqueConstraint("token_hash", name="uq_personal_access_tokens_hash"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = Column(String(64), nullable=False)
    token_hint = Column(String(16), nullable=False)
    name = Column(String(100), nullable=False)
    scopes = Column(String(200), nullable=False)
    created_at = Column(DateTime, nullable=False)
    expires_at = Column(DateTime)
    last_used_at = Column(DateTime)
    revoked_at = Column(DateTime)
