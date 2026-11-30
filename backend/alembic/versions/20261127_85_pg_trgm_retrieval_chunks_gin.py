"""Add PostgreSQL pg_trgm GIN index on retrieval_projection_chunks(text).

Revision ID: 20261127_85
Revises: 20261127_84
"""
from alembic import op

revision = "20261127_85"
down_revision = "20261127_84"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_retrieval_projection_chunks_text_trgm "
            "ON retrieval_projection_chunks USING gin (text gin_trgm_ops)"
        )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_retrieval_projection_chunks_text_trgm")
