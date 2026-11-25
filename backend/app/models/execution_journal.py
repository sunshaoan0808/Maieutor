"""Metadata-only durable Agent execution journal for a single conversation turn.

No prompts, assistant text, raw tool arguments/results or private reasoning.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class ChatExecutionEvent(Base):
    __tablename__ = "chat_execution_events"
    __table_args__ = (
        UniqueConstraint("turn_id", "seq", name="uq_chat_execution_event_seq"),
        Index("ix_chat_execution_events_owner_run_seq", "user_id", "conversation_id", "turn_id", "seq"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False)
    turn_id = Column(String(36), ForeignKey("chat_turns.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    type = Column(String(40), nullable=False)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
