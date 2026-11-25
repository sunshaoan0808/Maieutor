"""Versioned first-party display data scoped by account, conversation and message."""
from sqlalchemy import JSON, CheckConstraint, Column, ForeignKeyConstraint, Integer, String

from app.database import Base


class ChatUIBlock(Base):
    __tablename__ = "chat_message_blocks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "conversation_id"], ["chat_conversations.user_id", "chat_conversations.id"],
            name="fk_chat_block_owner_conversation", ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["conversation_id", "source_message_id"], ["chat_messages.conversation_id", "chat_messages.id"],
            name="fk_chat_block_conversation_message", ondelete="CASCADE",
        ),
        CheckConstraint("version >= 1", name="ck_chat_block_version"),
    )

    conversation_id = Column(Integer, primary_key=True)
    block_id = Column(String(36), primary_key=True)
    user_id = Column(Integer, nullable=False, index=True)
    source_message_id = Column(Integer, nullable=False, index=True)
    version = Column(Integer, nullable=False)
    payload = Column(JSON(none_as_null=True), nullable=False)
