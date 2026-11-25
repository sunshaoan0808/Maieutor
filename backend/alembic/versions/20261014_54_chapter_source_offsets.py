"""LP4 source offsets for chapter-level verifiable evidence.

Revision ID: 20261014_54
Revises: 20261014_53
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_54"
down_revision = "20261014_53"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("chapters", sa.Column("source_start", sa.Integer(), nullable=True))
    op.add_column("chapters", sa.Column("source_end", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("chapters", "source_end")
    op.drop_column("chapters", "source_start")
