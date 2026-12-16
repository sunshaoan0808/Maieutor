"""Agora 市集：世界快照发布/浏览/复制/下架。"""
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Index,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.utc import utc_now_db


class AgoraListing(Base):
    __tablename__ = "agora_listings"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "source_world_id",
            name="uq_agora_owner_source_world",
        ),
        Index("ix_agora_owner", "owner_id"),
        Index("ix_agora_updated", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    source_world_id: Mapped[int] = mapped_column(
        ForeignKey("worlds.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(50), default="")
    story: Mapped[str] = mapped_column(Text, default="")
    learner_profile: Mapped[str] = mapped_column(Text, default="")
    companions_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=utc_now_db, onupdate=utc_now_db
    )
