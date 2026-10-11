"""External session identity and ordered ledger; content stays in native chat."""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func
from app.database import Base


class ExternalChatSession(Base):
    __tablename__ = "external_chat_sessions"
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "external_session_id", name="uq_external_chat_session_identity"),
        UniqueConstraint("conversation_id", name="uq_external_chat_session_conversation"),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(32), nullable=False)
    external_session_id = Column(String(256), nullable=False)
    # SET NULL preserves the identity after deletion, preventing replay resurrection.
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="SET NULL"))
    status = Column(String(20), nullable=False, server_default="active")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    last_synced_at = Column(DateTime, nullable=False, server_default=func.now())
    # Leading turns already distilled by an applied ChatGPT checkpoint.
    checkpointed_turns = Column(Integer, nullable=False, default=0, server_default="0")


class ExternalChatTurn(Base):
    __tablename__ = "external_chat_turns"
    __table_args__ = (
        UniqueConstraint("external_session_row_id", "sequence_no", name="uq_external_chat_turn_sequence"),
        UniqueConstraint("conversation_id", "internal_turn_id", name="uq_external_chat_turn_identity"),
    )
    id = Column(Integer, primary_key=True)
    external_session_row_id = Column(Integer, ForeignKey("external_chat_sessions.id", ondelete="CASCADE"), nullable=False)
    conversation_id = Column(Integer, ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False)
    sequence_no = Column(Integer, nullable=False)
    internal_turn_id = Column(String(36), nullable=False)
    turn_fingerprint = Column(String(64), nullable=False)
    sync_status = Column(String(20), nullable=False, default="confirmed", server_default="confirmed")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, onupdate=func.now())


class ExternalChatSettings(Base):
    """Per-user choice of who distils memory from synced chats; no row means the default."""

    __tablename__ = "external_chat_settings"
    __table_args__ = (
        CheckConstraint("memory_source IN ('internal', 'mcp')", name="ck_external_chat_settings_memory_source"),
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    memory_source = Column(String(16), nullable=False, default="internal", server_default="internal")
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class ExternalChatCheckpoint(Base):
    """Applied ChatGPT checkpoints: makes a resend a no-op and records counts, never content."""

    __tablename__ = "external_chat_checkpoints"
    __table_args__ = (
        UniqueConstraint("external_session_row_id", "fingerprint", name="uq_external_chat_checkpoint_fingerprint"),
        CheckConstraint("covered_turns >= 1", name="ck_external_chat_checkpoints_covered_turns"),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    external_session_row_id = Column(Integer, ForeignKey("external_chat_sessions.id", ondelete="CASCADE"), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    covered_turns = Column(Integer, nullable=False)
    result = Column(Text, nullable=False)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
