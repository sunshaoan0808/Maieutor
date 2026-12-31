"""课时内交互式苏格拉底教练：每一轮记录（独立于学习进度/报告）。"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.utc import utc_now_db


class LessonTutorTurn(Base):
    __tablename__ = "lesson_tutor_turns"
    __table_args__ = (
        Index("ix_lesson_tutor_turns_user_chapter", "user_id", "chapter_id"),
        Index("ix_lesson_tutor_turns_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id", ondelete="CASCADE"))
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "assistant" / "user"
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # "explain" / "question" / "answer" / "feedback" / "hint"
    content: Mapped[str] = mapped_column(Text, nullable=False)
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)  # 仅 feedback: "pass" / "partial" / "fail"
    step: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)  # 1..3 对应 key_points
    tokens_used: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", server_default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
