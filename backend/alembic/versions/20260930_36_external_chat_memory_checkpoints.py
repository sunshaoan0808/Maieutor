"""Per-user memory source for synced chats and the ChatGPT checkpoint ledger."""
from alembic import op
import sqlalchemy as sa

revision = "20260930_36"
down_revision = "20260930_35"
branch_labels = None
depends_on = None


def upgrade():
    # A constant default keeps this a native ADD COLUMN on SQLite (no table rebuild).
    with op.batch_alter_table("external_chat_sessions") as batch:
        batch.add_column(
            sa.Column("checkpointed_turns", sa.Integer(), nullable=False, server_default="0")
        )
    op.create_table(
        "external_chat_settings",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("memory_source", sa.String(16), nullable=False, server_default="internal"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("memory_source IN ('internal', 'mcp')", name="ck_external_chat_settings_memory_source"),
    )
    op.create_table(
        "external_chat_checkpoints",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "external_session_row_id",
            sa.Integer(),
            sa.ForeignKey("external_chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("covered_turns", sa.Integer(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("external_session_row_id", "fingerprint", name="uq_external_chat_checkpoint_fingerprint"),
        sa.CheckConstraint("covered_turns >= 1", name="ck_external_chat_checkpoints_covered_turns"),
    )


def downgrade():
    op.drop_table("external_chat_checkpoints")
    op.drop_table("external_chat_settings")
    with op.batch_alter_table("external_chat_sessions") as batch:
        batch.drop_column("checkpointed_turns")
