"""AI 写权限三级配置、待确认动作与执行审计模型。"""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.sql import func

from app.database import Base
from app.utils.utc import utc_now_db


class AiPermissionSetting(Base):
    """Per-user write-permission mode for AI tool calls."""

    __tablename__ = "ai_permission_settings"

    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    mode = Column(
        String(20), nullable=False, default="readonly", server_default="readonly",
        comment="readonly|confirm|manage",
    )
    updated_at = Column(
        DateTime, nullable=False, server_default=func.now(), onupdate=utc_now_db,
    )


class AiPendingAction(Base):
    """A write tool call awaiting explicit user approval."""

    __tablename__ = "ai_pending_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool = Column(String(120), nullable=False)
    args_json = Column(Text, nullable=False, default="{}")
    summary = Column(String(300), nullable=False, default="")
    status = Column(
        String(20), nullable=False, default="pending", server_default="pending",
        comment="pending|approved|rejected|expired",
    )
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    decided_at = Column(DateTime, nullable=True)
    result_json = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    # Internal execution context (conversation/turn/call ids) needed to replay
    # the action after approval; never shown to the user.
    context_json = Column(Text, nullable=True)


class AiActionLog(Base):
    """Audit trail for AI write actions (auto-run or user-decided)."""

    __tablename__ = "ai_action_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    tool = Column(String(120), nullable=False)
    args_digest = Column(String(64), nullable=False, default="")
    before_json = Column(Text, nullable=True)
    after_json = Column(Text, nullable=True)
    approved = Column(Boolean, nullable=False, default=True, server_default="1")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
