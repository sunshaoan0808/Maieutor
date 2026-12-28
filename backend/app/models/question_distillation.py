"""Versioned question source & 3-tier progressive distillation models.

Tier 0 (`QuestionSource`): lossless, deterministic per-question extraction with
shared parent passages, sub-question paths, multimodal page-image refs, and
cross-file answer key provenance (0 LLM tokens).
Tier 1 & Tier 2 (`QuestionAnalysis`): lightweight whole-paper structural scan
(`tier1_scan`) plus Just-in-Time deep pedagogical dissection (`tier2_deep`) and
single-user dispute tracking, strictly scoped per owner.
"""
from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Column,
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


class QuestionSource(Base):
    __tablename__ = "question_sources"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "source_kind",
            "source_id",
            "source_revision",
            "locator",
            "part_path",
            name="uq_question_sources_identity",
        ),
        Index(
            "ix_question_sources_owner_source_active",
            "user_id",
            "source_kind",
            "source_id",
            "is_active",
        ),
        Index(
            "ix_question_sources_owner_chapter_active",
            "user_id",
            "chapter_id",
            "is_active",
        ),
        Index(
            "ix_question_sources_owner_usability",
            "user_id",
            "usability_level",
            "is_active",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    source_kind = Column(String(32), nullable=False)  # exam | textbook | chapter | structured_json | chat | wrong_question
    source_id = Column(Integer, nullable=False, default=0)  # material_id or 0 for stateless chat
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True, index=True)
    source_revision = Column(String(64), nullable=False)
    locator = Column(String(120), nullable=False)  # e.g. item:1, line:42, json:0
    part_path = Column(String(80), nullable=False, default="")  # e.g. "", "(1)", "大题3/第2问"
    item_no = Column(String(32), nullable=False, default="")
    item_revision = Column(String(64), nullable=False)
    parent_ref = Column(String(120), nullable=True)
    shared_context = Column(Text, nullable=True)
    stem = Column(Text, nullable=False)
    options_json = Column(JSON, nullable=True)
    official_answer = Column(Text, nullable=True)
    answer_origin = Column(String(24), nullable=False, default="none")  # official_key | cross_file_key | inline_key | user_corrected | model_derived | none
    answer_source_ref = Column(JSON, nullable=True)
    page_no = Column(Integer, nullable=True)
    line_no = Column(Integer, nullable=True)
    page_image_refs = Column(JSON, nullable=True)
    needs_visual = Column(Boolean, nullable=False, default=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    is_active = Column(Boolean, nullable=False, default=True)
    usability_level = Column(String(24), nullable=False, default="practice")  # needs_check | practice | verifiable | reserved
    dispute_state = Column(String(24), nullable=False, default="none")  # none | disputed | resolved_updated | resolved_valid
    dispute_note = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class QuestionAnalysis(Base):
    __tablename__ = "question_analyses"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "question_source_id",
            "item_revision",
            "tier",
            "analyzer_version",
            name="uq_question_analyses_identity",
        ),
        Index(
            "ix_question_analyses_owner_tier_status",
            "user_id",
            "tier",
            "status",
        ),
        Index(
            "ix_question_analyses_owner_capability",
            "user_id",
            "capability_tag",
            "status",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    question_source_id = Column(
        Integer,
        ForeignKey("question_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    item_revision = Column(String(64), nullable=False)
    tier = Column(String(16), nullable=False)  # tier1_scan | tier2_deep
    analyzer_version = Column(String(32), nullable=False, default="v1")
    status = Column(String(24), nullable=False, default="ready")  # ready | needs_check | disputed | superseded | disabled
    usability_level = Column(String(24), nullable=False, default="practice")  # needs_check | practice | verifiable | reserved
    capability_tag = Column(String(120), nullable=False, default="")
    structural_signature = Column(String(320), nullable=False, default="")
    novel_vs_sibling = Column(Boolean, nullable=False, default=True)
    payload_json = Column(JSON, nullable=False, default=dict)
    model_name = Column(String(120), nullable=True)
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
