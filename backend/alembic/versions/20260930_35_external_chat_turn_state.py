"""Track provisional versus confirmed external chat turns."""
from alembic import op
import sqlalchemy as sa

revision = "20260930_35"
down_revision = "20260930_34"
branch_labels = None
depends_on = None


def upgrade():
    # SQLite can ADD COLUMN with a constant default, but not CURRENT_TIMESTAMP.
    # Add updated_at nullable first, backfill deterministically, then tighten it
    # with batch mode so the same migration works on SQLite and PostgreSQL.
    with op.batch_alter_table("external_chat_turns") as batch:
        batch.add_column(
            sa.Column("sync_status", sa.String(20), nullable=False, server_default="confirmed")
        )
        batch.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))
    op.execute(
        sa.text("UPDATE external_chat_turns SET updated_at = created_at WHERE updated_at IS NULL")
    )
    with op.batch_alter_table("external_chat_turns") as batch:
        batch.alter_column("updated_at", existing_type=sa.DateTime(), nullable=False)


def downgrade():
    with op.batch_alter_table("external_chat_turns") as batch:
        batch.drop_column("updated_at")
        batch.drop_column("sync_status")
