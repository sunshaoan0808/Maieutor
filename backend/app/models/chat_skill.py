"""Owner-scoped, prompt-only, reusable chat Skills. Never store executable code."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func
from app.database import Base


class ChatSkillDefinition(Base):
    __tablename__ = "chat_skill_definitions"
    __table_args__ = (UniqueConstraint("user_id", "slug", name="uq_chat_skill_user_slug"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    slug = Column(String(32), nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(String(500), nullable=False, server_default="")
    instructions = Column(Text, nullable=False)
    enabled = Column(Boolean, nullable=False, server_default="1", default=True)
    revision = Column(Integer, nullable=False, server_default="1", default=1)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
