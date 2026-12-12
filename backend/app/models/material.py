"""学习资料相关模型"""
import hashlib

from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, Float, ForeignKey, Index, Integer, JSON, SmallInteger, String, Text, UniqueConstraint, event
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func, false
from app.database import Base


def material_content_digest(content: str | None) -> str | None:
    """Digest of canonical material text, shared with its retrieval projections."""
    if content is None:
        return None
    return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()


class Material(Base):
    """学习资料表"""
    __tablename__ = "materials"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    title = Column(String(200), nullable=False, comment="资料标题")
    file_path = Column(String(500), comment="文件路径")
    file_type = Column(String(20), comment="文件类型: pdf, docx, md, txt")
    file_hash = Column(String(64), index=True, comment="文件内容哈希 (sha256)")
    content_hash = Column(String(64), index=True, comment="解析文本哈希 (sha256)")
    content = Column(Text, comment="解析后的文本内容")
    content_status = Column(String(20), default="pending", comment="内容状态: pending, partial, extracted, failed")
    outline_status = Column(String(20), nullable=False, default="pending", server_default="pending", comment="目录拆章状态: pending, ready, scanned, failed")
    doc_role = Column(String(24), nullable=False, default="textbook", server_default="textbook", index=True, comment="资料角色: textbook, notes, exam, reference")
    doc_role_source = Column(String(16), nullable=False, default="auto", server_default="auto", comment="角色来源: auto, manual")
    page_count = Column(Integer, nullable=True, comment="PDF 总页数")
    pdf_text_layer = Column(Boolean, nullable=True, comment="Native text-layer probe; NULL means unverified")
    book_mindmap_source = Column(Text, nullable=True, comment="全书静态大纲思维导图源码")
    dynamic_roadmap_json = Column(Text, nullable=True, comment="AI 动态推荐学习路线 JSON")
    extraction_report = Column(
        Text,
        nullable=True,
        comment="解析体检报告(JSON): 坏字率/图像页/字体嵌入状态与建议动作",
    )
    parse_error = Column(Text, nullable=True, comment="解析失败原因(截断)")
    parse_attempts = Column(
        Integer, nullable=False, default=0, server_default="0", comment="解析尝试次数"
    )
    parse_started_at = Column(DateTime, nullable=True, comment="本次解析开始时间")
    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), comment="更新时间")

    # 关联关系
    chapters = relationship("Chapter", back_populates="material", cascade="all, delete-orphan")
    goals = relationship("Goal", back_populates="material", cascade="all, delete-orphan")
    notes = relationship("Note", back_populates="material")


@event.listens_for(Material.content, "set")
def _keep_content_hash_current(target, value, _oldvalue, _initiator):
    # Retrieval trusts this digest to skip loading bodies, so every ORM write of
    # ``content`` must refresh it. Code must not update ``content`` via Core SQL.
    target.content_hash = material_content_digest(value)


class Chapter(Base):
    """章节/知识点表"""
    __tablename__ = "chapters"

    id = Column(Integer, primary_key=True, autoincrement=True)
    material_id = Column(Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料")
    parent_id = Column(Integer, ForeignKey("chapters.id"), comment="父章节ID（支持层级结构）")
    title = Column(String(200), nullable=False, comment="章节标题")
    content = Column(Text, comment="章节内容")
    source_start = Column(Integer, nullable=True, comment="章节起点：资料正文字符偏移")
    source_end = Column(Integer, nullable=True, comment="章节终点：资料正文字符偏移")
    page_start = Column(Integer, nullable=True, comment="PDF 起始页（1-based）")
    page_end = Column(Integer, nullable=True, comment="PDF 结束页（1-based）")
    content_status = Column(String(20), nullable=False, default="ready", server_default="ready", comment="章节正文提取状态: pending, ready, scanned, failed")
    prepared_content_hash = Column(String(64), nullable=True)
    mindmap_source = Column(Text, nullable=True, comment="本章定稿细粒度思维导图源码")
    mindmap_updated_at = Column(DateTime, nullable=True, comment="本章导图最后更新时间")
    order_index = Column(Integer, comment="章节顺序")
    lesson_json = Column(JSON, nullable=True, comment="课时包: 目标/要点/术语/小结")
    mastery_level = Column(Float, default=0.0, comment="掌握程度 0-100")
    created_at = Column(DateTime, server_default=func.now(), comment="创建时间")

    # 关联关系
    material = relationship("Material", back_populates="chapters")
    parent = relationship("Chapter", remote_side=[id], back_populates="children")
    children = relationship("Chapter", back_populates="parent", cascade="all, delete-orphan")
    questions = relationship("Question", back_populates="chapter")
    study_sessions = relationship("StudySession", back_populates="chapter")
    pomodoros = relationship("Pomodoro", back_populates="chapter")
    notes = relationship("Note", back_populates="chapter")


class ChapterPrepJob(Base):
    """Restart-safe local PDF preparation; no model calls in this queue."""
    __tablename__ = "chapter_prep_jobs"
    __table_args__ = (
        UniqueConstraint("material_id", "chapter_id", "stage", name="uq_chapter_prep_job_stage"),
        CheckConstraint("status IN ('queued', 'running', 'ready', 'failed', 'cancelled')", name="ck_chapter_prep_job_status"),
        CheckConstraint("attempts >= 0", name="ck_chapter_prep_job_attempts"),
        Index("ix_chapter_prep_claim", "status", "priority", "sequence_hint", "available_at"),
        Index("ix_chapter_prep_lease", "status", "lease_expires_at"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    material_id = Column(Integer, ForeignKey("materials.id", ondelete="CASCADE"), nullable=False, index=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False, index=True)
    stage = Column(String(24), nullable=False, default="prepare", server_default="prepare")
    priority = Column(SmallInteger, nullable=False, default=50, server_default="50")
    sequence_hint = Column(Integer, nullable=False, default=0, server_default="0")
    status = Column(String(16), nullable=False, default="queued", server_default="queued")
    lease_owner = Column(String(120), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    last_error = Column(Text, nullable=True)
    available_at = Column(DateTime, nullable=False, server_default=func.now())
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())
