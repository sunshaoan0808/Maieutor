"""Phase-2 material/chapter mindmap columns.

Revision ID: 20261209_89
Revises: 20261208_88

Reconciled with fork migration 20261212_97_chapter_prep, which already creates the same
schema.  This upstream branch revision is intentionally a no-op.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261209_89"
down_revision = "20261208_88"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
