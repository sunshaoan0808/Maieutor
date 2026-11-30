"""Store direct JEV System One / Decisions endpoint credentials on tool router settings.

Revision ID: 20261127_83
Revises: 20261125_82
"""
from alembic import op
import sqlalchemy as sa

revision = "20261127_83"
down_revision = "20261125_82"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_tool_router_settings", sa.Column("base_url", sa.String(500), nullable=True))
    op.add_column("ai_tool_router_settings", sa.Column("api_key", sa.String(500), nullable=True))


def downgrade():
    op.drop_column("ai_tool_router_settings", "api_key")
    op.drop_column("ai_tool_router_settings", "base_url")
