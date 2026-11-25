"""Owner-scoped temporary side-thread clarifications for unknown terms/concepts."""
from __future__ import annotations

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, text

from app.database import Base
from app.utils.utc import utc_now_db


class ChatSideThread(Base):
    __tablename__ = "chat_side_threads"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="SET NULL"), nullable=True, index=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="SET NULL"), nullable=True)

    term = Column(String(200), nullable=False)
    source_excerpt = Column(Text, nullable=True)
    messages_json = Column(JSON, nullable=False, default=list)

    confusion_point = Column(String(400), nullable=True)
    resolution_summary = Column(String(500), nullable=True)
    review_prompt = Column(String(500), nullable=True)
    review_answer = Column(Text, nullable=True)
    distill_model = Column(String(120), nullable=True)

    status = Column(String(24), nullable=False, default="open", server_default="open")
    inject_main_context = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    anki_card_id = Column(Integer, ForeignKey("anki_cards.id", ondelete="SET NULL"), nullable=True)
    anki_dismissed = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    created_at = Column(DateTime, nullable=False, default=utc_now_db)
    updated_at = Column(DateTime, nullable=False, default=utc_now_db, onupdate=utc_now_db)

    __table_args__ = (
        Index("ix_side_threads_owner_conv", "user_id", "conversation_id", "updated_at"),
        Index("ix_side_threads_owner_status", "user_id", "status", "updated_at"),
    )
