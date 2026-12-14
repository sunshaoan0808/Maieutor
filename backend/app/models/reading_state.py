"""阅读进度 / 书签 / 批注：按最新位置覆盖写入，并按原文片段兜底定位。"""
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base

# 定位锚点：offset 是主键，quote/prefix/suffix 与 content_hash 用于内容变化后的
# 兜底重定位（参考 Readium/W3C TextQuote 思路，自行实现，不引入外部代码）。
MAX_ANCHOR_QUOTE = 240
MAX_ANCHOR_AFFIX = 80
MAX_CONTENT_HASH = 40


class MaterialReadingProgress(Base):
    """每位用户对每份资料只有一条阅读进度，按最新位置覆盖写入。"""

    __tablename__ = "material_reading_progress"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    material_id = Column(
        Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料"
    )
    offset = Column(
        Integer, nullable=False, default=0, server_default="0", comment="正文内字符偏移"
    )
    percent = Column(
        Float, nullable=False, default=0, server_default="0", comment="阅读百分比，0~100"
    )
    chapter_title = Column(String(200), nullable=True, comment="最后停留章节标题")
    quote = Column(
        Text, nullable=True, comment="停驻处原文片段，内容变更后据此重新定位"
    )
    quote_prefix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="片段前文，用于消歧")
    quote_suffix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="片段后文，用于消歧")
    content_hash = Column(
        String(MAX_CONTENT_HASH), nullable=True, comment="写入时正文指纹，用于判断偏移是否失效"
    )
    locator = Column(
        Text, nullable=True,
        comment="跨视图定位（JSON）：EPUB 的 CFI/spine 或 PDF 的页码与归一化矩形",
    )
    device_id = Column(String(64), nullable=True, comment="最近写入的设备标识，便于排查多端覆盖")
    mode = Column(
        String(16), nullable=True, comment="最近写入的阅读模式：text（正文偏移）/ pdf（页码）/ epub（章节序号）"
    )
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False, comment="更新时间"
    )

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "material_id",
            name="uq_material_reading_progress_user_material",
        ),
    )


class MaterialBookmark(Base):
    """书签：阅读器里主动标记的位置，一份资料可以有很多条。"""

    __tablename__ = "material_bookmarks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    material_id = Column(
        Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料"
    )
    offset = Column(
        Integer, nullable=False, default=0, server_default="0", comment="正文内字符偏移"
    )
    percent = Column(
        Float, nullable=False, default=0, server_default="0", comment="阅读百分比，0~100"
    )
    label = Column(String(200), nullable=True, comment="书签标题，最长 200 字符")
    chapter_title = Column(String(200), nullable=True, comment="所在章节标题，列表里当上下文")
    quote = Column(Text, nullable=True, comment="书签处原文片段，内容变更后据此重新定位")
    quote_prefix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="片段前文，用于消歧")
    quote_suffix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="片段后文，用于消歧")
    content_hash = Column(
        String(MAX_CONTENT_HASH), nullable=True, comment="写入时正文指纹，用于判断偏移是否失效"
    )
    locator = Column(
        Text, nullable=True,
        comment="跨视图定位（JSON）：EPUB 的 spine+CFI 或 PDF 的页码与归一化矩形",
    )
    created_at = Column(DateTime, server_default=func.now(), nullable=False, comment="创建时间")


class MaterialAnnotation(Base):
    """批注：用户对选中文字写的笔记，quote 为原文摘录。"""

    __tablename__ = "material_annotations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True, comment="所属用户")
    material_id = Column(
        Integer, ForeignKey("materials.id"), nullable=False, index=True, comment="所属资料"
    )
    quote = Column(Text, nullable=False, comment="选中文字，最长 2000 字符")
    start_offset = Column(
        Integer, nullable=False, default=-1, server_default="-1",
        comment="相对正文的起始字符偏移，无偏移时 -1",
    )
    end_offset = Column(
        Integer, nullable=False, default=-1, server_default="-1",
        comment="相对正文的结束字符偏移，无偏移时 -1",
    )
    body = Column(Text, nullable=False, comment="批注正文，最长 5000 字符")
    color = Column(
        String(16), nullable=False, default="amber", server_default="amber", comment="批注颜色"
    )
    chapter_title = Column(String(200), nullable=True, comment="所在章节标题，列表里当上下文")
    quote_prefix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="摘录前文，用于消歧")
    quote_suffix = Column(String(MAX_ANCHOR_AFFIX), nullable=True, comment="摘录后文，用于消歧")
    content_hash = Column(
        String(MAX_CONTENT_HASH), nullable=True, comment="写入时正文指纹，用于判断偏移是否失效"
    )
    locator = Column(
        Text, nullable=True,
        comment="跨视图定位（JSON）：EPUB 的 spine+CFI 或 PDF 的页码与归一化矩形",
    )
    created_at = Column(DateTime, server_default=func.now(), nullable=False, comment="创建时间")
    updated_at = Column(
        DateTime, server_default=func.now(), onupdate=func.now(), nullable=False, comment="更新时间"
    )
