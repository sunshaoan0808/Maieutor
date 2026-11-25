"""Persisted user-confirmed multi-task plan proposal."""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, text
from sqlalchemy.sql import func

from app.database import Base


class StudyPlanProposal(Base):
    __tablename__ = "study_plan_proposals"
    __table_args__ = (
        Index("ix_study_plan_proposals_user", "user_id"),
        Index("ix_study_plan_proposals_user_material","user_id","material_id"),
        Index("uq_study_plan_proposals_one_pending_material","user_id","material_id",
              unique=True,
              sqlite_where=text("source='material_start' AND status='pending'"),
              postgresql_where=text("source='material_start' AND status='pending'")),
        Index("uq_study_plan_proposals_coach_identity","user_id","conversation_id","turn_id","tool_call_id",
              unique=True),
    )

    id=Column(Integer,primary_key=True,autoincrement=True)
    user_id=Column(Integer,ForeignKey("users.id",ondelete="CASCADE"),nullable=False)
    source=Column(String(30),nullable=False)
    material_id=Column(Integer,ForeignKey("materials.id",ondelete="SET NULL"))
    goal_id=Column(Integer,ForeignKey("goals.id",ondelete="SET NULL"))
    conversation_id=Column(Integer,ForeignKey("chat_conversations.id",ondelete="SET NULL"))
    turn_id=Column(String(100))
    tool_call_id=Column(String(100))
    status=Column(String(20),nullable=False,server_default="pending",default="pending")
    revision=Column(Integer,nullable=False,server_default="1",default=1)
    preview_hash=Column(String(64))
    material_content_hash=Column(String(64))
    outline_revision=Column(String(64))
    goal_sync_version=Column(Integer)
    payload=Column(JSON,nullable=False)
    decision=Column(JSON)
    result=Column(JSON)
    created_at=Column(DateTime,nullable=False,server_default=func.now())
    decided_at=Column(DateTime)
    expires_at=Column(DateTime,nullable=False)
