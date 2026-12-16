"""Agora 市集表（agora_listings），SQLite/PG 方言无关。

Revision ID: 20261224_111_agora
Revises: 20261224_110_avatars
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_111_agora"
down_revision = "20261224_110_avatars"
branch_labels = None
depends_on = None


def _dialect_defaults() -> tuple:
    name = op.get_bind().dialect.name
    if name in ("postgresql", "postgres"):
        return sa.text("now()")
    return sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    now_default = _dialect_defaults()
    op.create_table(
        "agora_listings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False, comment="发布者用户ID"),
        sa.Column("source_world_id", sa.Integer(), nullable=False, comment="源世界ID"),
        sa.Column("name", sa.String(length=50), server_default="", nullable=False),
        sa.Column("story", sa.Text(), server_default="", nullable=False),
        sa.Column("learner_profile", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "companions_json", sa.Text(), server_default="[]", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=now_default,
            nullable=False,
            comment="创建时间",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=now_default,
            onupdate=now_default,
            nullable=False,
            comment="更新时间",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["source_world_id"], ["worlds.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_id",
            "source_world_id",
            name="uq_agora_owner_source_world",
        ),
    )
    op.create_index("ix_agora_owner", "agora_listings", ["owner_id"])
    op.create_index("ix_agora_updated", "agora_listings", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_agora_updated", table_name="agora_listings")
    op.drop_index("ix_agora_owner", table_name="agora_listings")
    op.drop_table("agora_listings")
