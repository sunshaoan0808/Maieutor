"""Durable attempt and notice state for background AI operations."""
from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint

from app.database import Base


class AIIssue(Base):
    __tablename__ = "ai_issues"
    __table_args__ = (
        UniqueConstraint("user_id", "operation", "conversation_id", name="uq_ai_issues_owner_job"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts AND max_attempts BETWEEN 1 AND 10",
                        name="ck_ai_issues_attempts"),
        CheckConstraint("status IN ('running', 'retrying', 'paused', 'resolved')", name="ck_ai_issues_status"),
        Index("ix_ai_issues_owner_status", "user_id", "operation", "status"),
        Index("ix_ai_issues_expiry", "operation", "status", "lease_expires_at"),
        Index("ix_ai_issues_conversation_id", "conversation_id"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False)
    operation = Column(String(50), nullable=False)
    status = Column(String(12), nullable=False)
    attempts = Column(Integer, nullable=False)
    max_attempts = Column(Integer, nullable=False)
    blocks_owner = Column(Boolean, nullable=False, default=False)
    code = Column(String(80))
    message = Column(String(400))
    action = Column(String(400))
    retryable = Column(Boolean, nullable=False, default=False)
    upstream_status = Column(Integer)
    upstream_code = Column(String(80))
    provider_name = Column(String(50))
    next_retry_at = Column(DateTime)
    lease_expires_at = Column(DateTime)
    dismissed_at = Column(DateTime)
    created_at = Column(DateTime, nullable=False)
    updated_at = Column(DateTime, nullable=False)
