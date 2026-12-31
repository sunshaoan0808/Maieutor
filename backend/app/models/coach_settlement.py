"""One durable, replayable post-lesson proposal per immutable source boundary."""
from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
)
from sqlalchemy.sql import func

from app.database import Base


class CoachLessonWakeup(Base):
    """Coalesced desktop work. Never discover lessons by scanning local chat history."""
    __tablename__ = 'coach_lesson_wakeups'
    __table_args__ = (
        ForeignKeyConstraint(['user_id', 'conversation_id'], ['chat_conversations.user_id', 'chat_conversations.id'],
                             ondelete='CASCADE'),
    )
    user_id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, primary_key=True)
    due_at = Column(DateTime, nullable=False, index=True)


class CoachSettlementProposal(Base):
    __tablename__ = "coach_settlement_proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "conversation_id"], ["chat_conversations.user_id", "chat_conversations.id"],
            ondelete="CASCADE",
        ),
        Index("ix_coach_settlement_due", "trigger", "status", "available_at"),
    )

    user_id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, primary_key=True)
    until_message_id = Column(Integer, primary_key=True)
    revision = Column(Integer, primary_key=True)
    trigger = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False)
    source_hash = Column(String(64))
    claim = Column(String(32))
    available_at = Column(DateTime, nullable=False)
    attempts = Column(Integer, nullable=False, default=0)
    payload = Column(JSON, nullable=False, default=dict)
    receipts = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
