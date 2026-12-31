"""学习者档案：账号级最多 5 份，含昵称/性别/教学语言。"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.utc import utc_now_db

MAX_PROFILES = 5
SUPPORTED_GENDERS = ("female", "male", "other", "unspecified")
SUPPORTED_KNOWLEDGE_LEVELS = ("unknown", "beginner", "intermediate", "advanced")
SUPPORTED_LANGUAGES = (
    "zh-CN",
    "en-US",
    "ja-JP",
    "ko-KR",
    "fr-FR",
    "de-DE",
    "es-ES",
    "pt-BR",
)


class LearnerProfile(Base):
    __tablename__ = "learner_profiles"
    __table_args__ = (
        CheckConstraint(
            "gender IN ('female','male','other','unspecified')",
            name="ck_learner_profile_gender",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(30), default="")
    gender: Mapped[str] = mapped_column(String(16), default="unspecified")
    teaching_language: Mapped[str] = mapped_column(String(12), default="zh-CN")
    occupation: Mapped[str] = mapped_column(String(60), default="", server_default="")
    knowledge_level: Mapped[str] = mapped_column(
        String(16), default="unknown", server_default="unknown"
    )
    learning_goal: Mapped[str] = mapped_column(
        String(200), default="", server_default=""
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
