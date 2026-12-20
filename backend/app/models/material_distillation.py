"""Versioned silent distillation records for chapters, books, and exam papers.

Strictly separated from learner states and preferences: stores objective source-grounded
knowledge rules, conclusion boundaries, verified counterexamples, and exam playbooks.
"""
from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class MaterialDistillation(Base):
    __tablename__ = "material_distillations"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "material_id",
            "scope_key",
            "source_hash",
            "extractor_version",
            name="uq_material_distillations_identity",
        ),
        Index(
            "ix_material_distillations_lookup",
            "user_id",
            "material_id",
            "scope",
            "status",
        ),
        Index(
            "ix_material_distillations_chapter_lookup",
            "user_id",
            "chapter_id",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=True, index=True)
    scope = Column(String(20), nullable=False)  # chapter | book | exam
    scope_key = Column(String(64), nullable=False)  # ch:<id> | book | exam
    source_hash = Column(String(64), nullable=False)
    extractor_version = Column(String(32), nullable=False, default="v1")
    status = Column(String(24), nullable=False, default="auto_verified")  # auto_verified | human_confirmed | needs_review | reverted
    summary_index = Column(Text, nullable=False, default="")
    payload_json = Column(JSON, nullable=False, default=dict)
    previous_payload_json = Column(JSON, nullable=True)
    model_name = Column(String(120), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
