"""User-owned prompt-only chat Skills.

Revision ID: 20261115_72
Revises: 20261115_71
"""
from alembic import op
import sqlalchemy as sa

revision = "20261115_72"
down_revision = "20261115_71"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_skill_definitions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slug", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "slug", name="uq_chat_skill_user_slug"),
    )
    op.create_index("ix_chat_skill_definitions_user_id", "chat_skill_definitions", ["user_id"])


def downgrade():
    op.drop_index("ix_chat_skill_definitions_user_id", table_name="chat_skill_definitions")
    op.drop_table("chat_skill_definitions")
