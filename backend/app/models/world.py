"""世界与三位同伴：每个用户有若干世界，任一时刻只有一个激活。

同伴固定占三个槽位（npc_a / npc_b / npc_c），每个槽位一份设定：
name / bio / pronoun / personality / avatar_url。世界另带 story 与 learner_profile。
"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.utils.utc import utc_now_db


class World(Base):
    __tablename__ = "worlds"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(50), default="")
    story: Mapped[str] = mapped_column(Text, default="")
    learner_profile: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)

    companions: Mapped[list["WorldCompanion"]] = relationship(
        back_populates="world",
        cascade="all, delete-orphan",
        order_by="WorldCompanion.slot",
    )


class WorldCompanion(Base):
    __tablename__ = "world_companions"
    __table_args__ = (
        CheckConstraint("slot IN ('npc_a', 'npc_b', 'npc_c')", name="ck_world_companion_slot"),
        UniqueConstraint("world_id", "slot", name="uq_world_companion_world_slot"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    world_id: Mapped[int] = mapped_column(
        ForeignKey("worlds.id", ondelete="CASCADE"), index=True
    )
    slot: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(50), default="")
    bio: Mapped[str] = mapped_column(String(200), default="")
    pronoun: Mapped[str] = mapped_column(String(20), default="")
    personality: Mapped[str] = mapped_column(Text, default="")
    avatar_url: Mapped[str] = mapped_column(String(500), default="", server_default="")

    world: Mapped[World] = relationship(back_populates="companions")
