"""Add external_mcp_servers table for user-configured external MCP client servers.

Revision ID: 20261229_115
Revises: 20261227_114
Create Date: 2026-12-29 03:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20261229_115"
down_revision = "20261227_114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "external_mcp_servers" not in tables:
        op.create_table(
            "external_mcp_servers",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=80), nullable=False),
            sa.Column("slug", sa.String(length=48), nullable=False),
            sa.Column("transport", sa.String(length=24), nullable=False, server_default="streamable_http"),
            sa.Column("url", sa.String(length=500), nullable=False),
            sa.Column("auth_header_name", sa.String(length=64), nullable=True, server_default="Authorization"),
            sa.Column("encrypted_auth_token", sa.Text(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("tool_policy", sa.String(length=24), nullable=False, server_default="read_only"),
            sa.Column("cached_tools_json", sa.Text(), nullable=True),
            sa.Column("last_status", sa.String(length=24), nullable=False, server_default="untested"),
            sa.Column("last_error", sa.String(length=400), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("user_id", "slug", name="uq_external_mcp_servers_user_slug"),
        )

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("external_mcp_servers")}
    if "ix_external_mcp_servers_user_id" not in existing_indexes:
        op.create_index("ix_external_mcp_servers_user_id", "external_mcp_servers", ["user_id"])
    if "ix_external_mcp_servers_user_enabled" not in existing_indexes:
        op.create_index("ix_external_mcp_servers_user_enabled", "external_mcp_servers", ["user_id", "enabled"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "external_mcp_servers" in tables:
        op.drop_table("external_mcp_servers")
