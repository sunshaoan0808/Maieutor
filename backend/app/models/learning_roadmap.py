"""Persisted Stage-A roadmap diagnosis and confirmed route versions."""
from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text,
    UniqueConstraint, text,
)
from sqlalchemy.sql import func

from app.database import Base


class DiagnosticRun(Base):
    __tablename__ = "diagnostic_runs"
    __table_args__ = (
        Index("ix_diagnostic_runs_user_goal_status", "user_id", "goal_id", "status"),
        Index(
            "uq_diagnostic_runs_active_goal",
            "user_id", "goal_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id = Column(
        Integer, ForeignKey("chat_conversations.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    status = Column(String(20), nullable=False, default="active", server_default="active")
    direction_key = Column(String(40), nullable=False)
    coverage = Column(JSON, nullable=False, default=dict)
    prompt_version = Column(String(50), nullable=False, default="roadmap-diagnostic-v1")
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    started_at = Column(DateTime, nullable=False, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())


class LearningRoadmapVersion(Base):
    __tablename__ = "learning_roadmap_versions"
    __table_args__ = (
        UniqueConstraint("user_id", "goal_id", "version", name="uq_roadmap_version_goal_seq"),
        Index("ix_roadmap_versions_user_goal_status", "user_id", "goal_id", "status"),
        Index(
            "uq_roadmap_versions_active_goal",
            "user_id", "goal_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False, index=True)
    diagnostic_run_id = Column(
        Integer, ForeignKey("diagnostic_runs.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    base_version_id = Column(
        Integer, ForeignKey("learning_roadmap_versions.id", ondelete="SET NULL"), nullable=True,
    )
    version = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="draft", server_default="draft")
    direction_key = Column(String(40), nullable=False)
    target_level = Column(String(80), nullable=True)
    template_version = Column(String(50), nullable=False)
    generation_reason = Column(String(80), nullable=False, default="diagnostic")
    input_snapshot = Column(JSON, nullable=False)
    stages_nodes_snapshot = Column(JSON, nullable=False)
    content_hash = Column(String(64), nullable=False)
    preview_hash = Column(String(64), nullable=False)
    ai_summary = Column(Text, nullable=True)
    decision = Column(JSON, nullable=True)
    auto_shift_unlocked = Column(Boolean, nullable=False, default=False, server_default="false")
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    confirmed_at = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)
