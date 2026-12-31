"""Material highlight persistence."""
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class MaterialHighlight(Base):
    """A saved reader highlight, always owned by one user."""

    __tablename__ = "material_highlights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    material_id = Column(
        Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料"
    )
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=True, comment="所属章节")
    quote = Column(Text, nullable=False, comment="选中文字，最长 2000 字符")
    start_offset = Column(
        Integer, nullable=False, default=-1, server_default="-1",
        comment="相对正文的起始字符偏移，无偏移时 -1",
    )
    end_offset = Column(
        Integer, nullable=False, default=-1, server_default="-1",
        comment="相对正文的结束字符偏移，无偏移时 -1",
    )
    color = Column(
        String(16), nullable=False, default="amber", server_default="amber", comment="高亮颜色"
    )
    locator = Column(
        Text, nullable=True,
        comment="跨视图定位（JSON）：EPUB 的 CFI/spine 或 PDF 的页码与归一化矩形",
    )
    note = Column(Text, nullable=True, comment="备注")
    created_at = Column(DateTime, server_default=func.now(), nullable=False, comment="创建时间")
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False, comment="更新时间"
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "material_id",
            "start_offset",
            "end_offset",
            name="uq_material_highlights_user_material_offsets",
        ),
    )
