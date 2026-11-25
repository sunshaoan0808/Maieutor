"""Metadata-only Agent execution journal (additive).

Revision ID: 20261117_74
Revises: 20261117_73
"""
from alembic import op
import sqlalchemy as sa

revision = "20261117_74"
down_revision = "20261117_73"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_execution_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chat_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.String(36), sa.ForeignKey("chat_turns.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("turn_id", "seq", name="uq_chat_execution_event_seq"),
    )
    op.create_index(
        "ix_chat_execution_events_owner_run_seq", "chat_execution_events",
        ["user_id", "conversation_id", "turn_id", "seq"],
    )


def downgrade():
    op.drop_index("ix_chat_execution_events_owner_run_seq", table_name="chat_execution_events")
    op.drop_table("chat_execution_events")
