"""User-owned records for overnight learning replay (M6/M7)."""
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.sql import func
from app.database import Base


class MemorySleepRun(Base):
    __tablename__ = "memory_sleep_runs"
    __table_args__ = (UniqueConstraint("user_id", "local_date", name="uq_memory_sleep_user_date"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    local_date = Column(Date, nullable=False, index=True)
    status = Column(String(16), nullable=False, default="running")
    mode = Column(String(16), nullable=False, default="template")
    input_fingerprint = Column(String(64), nullable=False, default="")
    created_memory_ids = Column(JSON, nullable=False, default=list)
    staged_memory_ids = Column(JSON, nullable=False, default=list)
    suppressed_fingerprints = Column(JSON, nullable=False, default=list)
    dropped_sensitive_count = Column(Integer, nullable=False, default=0)
    error_summary = Column(String(255), nullable=True)
    started_at = Column(DateTime, nullable=False, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)


class CoachJournalEntry(Base):
    __tablename__ = "coach_journal_entries"
    __table_args__ = (UniqueConstraint("user_id", "local_date", name="uq_coach_journal_user_date"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    local_date = Column(Date, nullable=False, index=True)
    body = Column(Text, nullable=False)
    evidence_refs = Column(JSON, nullable=False, default=list)
    mode = Column(String(16), nullable=False, default="template")
    persona_id = Column(String(40), nullable=True)
    sleep_run_id = Column(Integer, ForeignKey("memory_sleep_runs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
