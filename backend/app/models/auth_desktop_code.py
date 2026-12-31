"""端侧登录交接使用的一次性登录码。"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.database import Base


class AuthDesktopCode(Base):
    """只保存明文码摘要，明文仅在签发响应中出现一次。"""

    __tablename__ = "auth_desktop_codes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True,
        comment="所属用户",
    )
    code_hash = Column(String(64), nullable=False, unique=True, comment="sha256 十六进制摘要")
    device_id = Column(String(64), nullable=True, comment="请求登录的端侧设备标识")
    expires_at = Column(DateTime(timezone=True), nullable=False, comment="过期时间（UTC）")
    consumed_at = Column(DateTime(timezone=True), nullable=True, comment="兑换时间（UTC）")
    created_at = Column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), comment="创建时间"
    )
