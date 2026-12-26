"""Add course-level learning outcomes to goals.

Revision ID: 20261226_117
Revises: 20261224_116
Create Date: 2026-12-26 12:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = "20261226_117"
down_revision = "20261224_116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("goals", sa.Column("course_outcomes", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("goals", "course_outcomes")
