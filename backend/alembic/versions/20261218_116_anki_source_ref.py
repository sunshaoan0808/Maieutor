"""Add source_ref column to anki_cards for highlight provenance."""
from alembic import op
import sqlalchemy as sa

revision = "20261218_116_anki_source_ref"
down_revision = "20261218_115_profile_ctx"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column(
        "anki_cards",
        sa.Column("source_ref", sa.JSON(), nullable=True, comment="来源证据快照（高亮/资料定位等）"),
    )

def downgrade() -> None:
    op.drop_column("anki_cards", "source_ref")
