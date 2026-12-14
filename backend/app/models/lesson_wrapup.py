"""结课产物：一节一章只留一份（自传 / 同伴群聊 / 下回续接点）。

对标 Socratopia 的结课三件套，但内容全部由我们自己的证据生成：
LessonPack 的要点与术语、本章错题、学生的划线笔记。
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.utc import utc_now_db


class LessonWrapup(Base):
    __tablename__ = "lesson_wrapups"
    __table_args__ = (
        UniqueConstraint("user_id", "chapter_id", name="uq_lesson_wrapup_user_chapter"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id", ondelete="CASCADE"), index=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), index=True)
    diary_md: Mapped[str] = mapped_column(Text, default="")
    group_lines: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), default=list
    )
    next_hook: Mapped[str] = mapped_column(String(120), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    degraded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_db, onupdate=utc_now_db
    )
