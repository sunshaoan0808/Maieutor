"""Phase-3 settlement and chapter learning state.

Revision ID: 20261209_91
Revises: 20261209_90

Reconciled with fork migration 20261219_118_phase3_models_backfill, which already creates the same
schema.  This upstream branch revision is intentionally a no-op.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261209_91"
down_revision = "20261209_90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
