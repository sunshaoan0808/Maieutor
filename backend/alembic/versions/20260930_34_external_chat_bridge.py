"""Minimal MCP external session mapping and ordered turn ledger."""
from alembic import op
import sqlalchemy as sa

revision = "20260930_34"
down_revision = "20260929_33"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "external_chat_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("external_session_id", sa.String(256), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_synced_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("user_id", "provider", "external_session_id", name="uq_external_chat_session_identity"),
        sa.UniqueConstraint("conversation_id", name="uq_external_chat_session_conversation"),
    )
    op.create_table(
        "external_chat_turns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("external_session_row_id", sa.Integer(), sa.ForeignKey("external_chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("internal_turn_id", sa.String(36), nullable=False),
        sa.Column("turn_fingerprint", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("external_session_row_id", "sequence_no", name="uq_external_chat_turn_sequence"),
        sa.UniqueConstraint("conversation_id", "internal_turn_id", name="uq_external_chat_turn_identity"),
    )


def downgrade():
    op.drop_table("external_chat_turns")
    op.drop_table("external_chat_sessions")
