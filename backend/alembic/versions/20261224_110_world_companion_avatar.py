"""同伴自定义头像：world_companions.avatar_url，SQLite/PG 方言无关。

Revision ID: 20261224_110_world_companion_avatar
Revises: 20261224_109_learner_profiles
"""
from alembic import op
import sqlalchemy as sa

revision = "20261224_110_world_companion_avatar"
down_revision = "20261224_109_learner_profiles"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column(
        "world_companions",
        sa.Column(
            "avatar_url",
            sa.String(length=500),
            server_default="",
            nullable=False,
            comment="自定义头像地址（限当前用户上传目录，空串表示未设置）",
        ),
    )

def downgrade() -> None:
    op.drop_column("world_companions", "avatar_url")
