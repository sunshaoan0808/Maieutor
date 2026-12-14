"""Q&A insight persistence: answers worth keeping, anchored to one material.

对标 open-notebook 的 SourceInsight：问答结论不再随对话滚走，落成一条
可回看的条目（问题 + 答案 + 出处页码），供阅读器「洞见」区与后续检索复用。
"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class MaterialInsight(Base):
    """One saved insight (usually a Q&A answer) about a material."""

    __tablename__ = "material_insights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    material_id = Column(
        Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料"
    )
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=True, comment="所属章节")
    kind = Column(
        String(16), nullable=False, default="qa", server_default="qa",
        comment="来源: qa（对话）/ manual（手动沉淀）",
    )
    question = Column(Text, nullable=True, comment="对应问题，手动沉淀可为空")
    answer = Column(Text, nullable=False, comment="结论正文")
    pages = Column(Text, nullable=True, comment="引用页码 JSON 数组，如 [254,255]")
    conversation_id = Column(Integer, nullable=True, comment="来源对话 ID（可为空）")
    digest = Column(String(64), nullable=False, comment="问题+答案摘要，用于幂等去重")
    created_at = Column(DateTime, server_default=func.now(), nullable=False, comment="创建时间")

    __table_args__ = (
        UniqueConstraint("user_id", "digest", name="uq_material_insights_user_digest"),
    )
