"""Durable chapter preparation queue and chapter-scoped retrieval manifests.

Revision ID: 20261211_99
Revises: 20261211_98

Reconciled with the fork migration 20261212_97_chapter_prep, which already
creates the same chapter_prep_jobs table and material/chapter/retrieval
columns.  This upstream branch revision is intentionally a no-op.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261211_99"
down_revision = "20261211_98"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
