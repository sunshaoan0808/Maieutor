"""Add per-persona cold quote knowledge bank (coach_persona_quotes).

Revision ID: 20261128_86
Revises: 20261127_85
"""
from alembic import op
import sqlalchemy as sa

revision = "20261128_86"
down_revision = "20261127_85"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "coach_persona_quotes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("persona_id", sa.String(40), sa.ForeignKey("coach_personas.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(120), nullable=True),
        sa.Column("scene", sa.String(32), nullable=False, server_default="general"),
        sa.Column("origin", sa.String(20), nullable=False, server_default="custom"),
        sa.Column("use_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_coach_persona_quotes_user_id", "coach_persona_quotes", ["user_id"])
    op.create_index("ix_coach_persona_quotes_persona_id", "coach_persona_quotes", ["persona_id"])
    op.create_index(
        "ix_coach_persona_quotes_owner_persona_scene",
        "coach_persona_quotes",
        ["user_id", "persona_id", "scene"],
    )


def downgrade():
    op.drop_index("ix_coach_persona_quotes_owner_persona_scene", table_name="coach_persona_quotes")
    op.drop_index("ix_coach_persona_quotes_persona_id", table_name="coach_persona_quotes")
    op.drop_index("ix_coach_persona_quotes_user_id", table_name="coach_persona_quotes")
    op.drop_table("coach_persona_quotes")
