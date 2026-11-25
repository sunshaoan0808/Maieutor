"""Persisted per-user data export jobs."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.sql import func
from app.database import Base


class AccountExport(Base):
    __tablename__ = "account_exports"
    __table_args__ = (
        Index("ix_account_exports_user_created", "user_id", "created_at"),
        Index("uq_account_exports_one_active", "user_id", unique=True,
              sqlite_where=text("status IN ('pending','running')"),
              postgresql_where=text("status IN ('pending','running')")),
    )
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(16), nullable=False, default="pending", server_default="pending")
    file_path = Column(String(500))
    size_bytes = Column(BigInteger)
    error = Column(String(80))
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    finished_at = Column(DateTime)
    expires_at = Column(DateTime)
