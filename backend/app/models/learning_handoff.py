"""One durable teaching position per learning goal and local study day."""
from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, JSON, UniqueConstraint, func, text

from app.database import Base


class LearningHandoff(Base):
    __tablename__ = "learning_handoffs"
    __table_args__ = (
        UniqueConstraint("goal_id", "study_date", name="uq_learning_handoff_goal_day"),
        CheckConstraint("version >= 1", name="ck_learning_handoff_version"),
    )

    id = Column(Integer, primary_key=True)
    goal_id = Column(Integer, ForeignKey("goals.id", ondelete="CASCADE"), nullable=False)
    study_date = Column(Date, nullable=False)
    version = Column(Integer, server_default=text("1"), nullable=False)
    content = Column(JSON, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), nullable=False)
