"""Independent active practice; never an interval-review schedule."""
from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.sql import func
from app.database import Base


class ChapterQuizAttempt(Base):
    __tablename__ = "chapter_quiz_attempts"
    __table_args__ = (UniqueConstraint("user_id", "attempt_id", name="uq_chapter_quiz_user_attempt"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    study_session_id = Column(Integer, ForeignKey("study_sessions.id", ondelete="SET NULL"), nullable=True)
    attempt_id = Column(String(36), nullable=False)
    status = Column(String(24), nullable=False, default="generating")
    questions_json = Column(JSON, nullable=False, default=list)
    answers_json = Column(JSON, nullable=False, default=dict)
    grade_json = Column(JSON, nullable=True)
    source_json = Column(JSON, nullable=False, default=dict)
    wrong_question_ids_json = Column(JSON, nullable=False, default=dict)
    score = Column(Float, nullable=True)
    error_code = Column(String(40), nullable=True)
    lease_token = Column(String(36), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)
