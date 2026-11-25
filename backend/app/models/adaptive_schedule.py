"""Stage B adaptive execution models: availability and auditable manual study time."""
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class LearningAvailability(Base):
    __tablename__ = "learning_availability"
    __table_args__ = (
        UniqueConstraint("user_id", "goal_id", name="uq_learning_availability_user_goal"),
        CheckConstraint("default_minutes >= 0 AND default_minutes <= 1440", name="ck_learning_availability_default_minutes"),
        Index("ix_learning_availability_user_mode", "user_id", "planning_mode"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    time_zone = Column(String(64), nullable=False, default="UTC", server_default="UTC")
    default_minutes = Column(Integer, nullable=False, default=120, server_default="120")
    weekday_minutes = Column(JSON, nullable=False, default=dict)
    auto_shift_unlocked = Column(Boolean, nullable=False, default=False, server_default="false")
    planning_mode = Column(String(20), nullable=False, default="legacy", server_default="legacy")
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    last_auto_shift_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class LearningDayOverride(Base):
    __tablename__ = "learning_day_overrides"
    __table_args__ = (
        UniqueConstraint("user_id", "goal_id", "local_date", name="uq_learning_day_override_user_goal_date"),
        CheckConstraint("available_minutes >= 0 AND available_minutes <= 1440", name="ck_learning_day_override_minutes"),
        Index("ix_learning_day_override_goal_date", "goal_id", "local_date"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    local_date = Column(Date, nullable=False)
    available_minutes = Column(Integer, nullable=False)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class ManualStudyTimeEntry(Base):
    __tablename__ = "manual_study_time_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "client_record_id", name="uq_manual_study_time_user_client"),
        CheckConstraint("minutes > 0 AND minutes <= 1440", name="ck_manual_study_time_minutes"),
        Index("ix_manual_study_time_goal_date", "goal_id", "local_date"),
        Index("ix_manual_study_time_user_voided", "user_id", "voided_at"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    roadmap_node_key = Column(String(100), nullable=True, index=True)
    local_date = Column(Date, nullable=False)
    started_at = Column(DateTime, nullable=True)
    ended_at = Column(DateTime, nullable=True)
    minutes = Column(Integer, nullable=False)
    time_precision = Column(String(20), nullable=False, default="date_total", server_default="date_total")
    note = Column(Text, nullable=True)
    client_record_id = Column(String(100), nullable=False)
    voided_at = Column(DateTime, nullable=True)
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
