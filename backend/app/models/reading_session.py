"""阅读会话：按心跳累计的阅读时长，供统计与连续天数使用。"""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String

from app.database import Base


class ReadingSession(Base):
    """一段连续的阅读会话；心跳间隔不超过 120 秒即视为同一段。"""

    __tablename__ = "reading_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属用户",
    )
    material_id = Column(
        Integer,
        ForeignKey("materials.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属资料",
    )
    mode = Column(
        String(16),
        nullable=False,
        server_default="text",
        comment="阅读模式：text（正文）/ pdf（页码）/ epub（章节）",
    )
    started_at = Column(DateTime, nullable=False, comment="会话开始（UTC）")
    ended_at = Column(DateTime, nullable=False, comment="最近一次心跳（UTC）")
    duration_seconds = Column(
        Integer, nullable=False, default=0, server_default="0", comment="累计阅读秒数"
    )

    __table_args__ = (
        Index("ix_reading_sessions_user_started", "user_id", "started_at"),
    )
