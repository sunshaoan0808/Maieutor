"""Account-owned external MCP server registrations."""
from __future__ import annotations

from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base
from app.utils.utc import utc_now_db


class ExternalMcpServer(Base):
    """User-configured external MCP server consumed by the coach as an MCP client."""

    __tablename__ = "external_mcp_servers"
    __table_args__ = (
        UniqueConstraint("user_id", "slug", name="uq_external_mcp_servers_user_slug"),
        Index("ix_external_mcp_servers_user_enabled", "user_id", "enabled"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    slug: Mapped[str] = mapped_column(String(48), nullable=False)
    transport: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="streamable_http",
        server_default="streamable_http",
    )
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    auth_header_name: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
        default="Authorization",
        server_default="Authorization",
    )
    encrypted_auth_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=sa.true(),
    )
    tool_policy: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="read_only",
        server_default="read_only",
    )
    cached_tools_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="untested",
        server_default="untested",
    )
    last_error: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utc_now_db,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utc_now_db,
        onupdate=utc_now_db,
        server_default=func.now(),
    )
