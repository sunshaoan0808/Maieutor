"""Durable post-lesson proposals and item receipts."""
import sqlalchemy as sa

from alembic import op

revision = "20261217_105"
down_revision = "20261217_104"
branch_labels = None
depends_on = None

TABLE = "coach_settlement_proposals"


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table('coach_lesson_wakeups'):
        op.create_table(
            'coach_lesson_wakeups',
            sa.Column('user_id', sa.Integer(), primary_key=True),
            sa.Column('conversation_id', sa.Integer(), primary_key=True),
            sa.Column('due_at', sa.DateTime(), nullable=False, index=True),
            sa.ForeignKeyConstraint(['user_id', 'conversation_id'],
                                    ['chat_conversations.user_id', 'chat_conversations.id'], ondelete='CASCADE'),
        )
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("conversation_id", sa.Integer(), primary_key=True),
        sa.Column("until_message_id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("trigger", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_hash", sa.String(64)),
        sa.Column("claim", sa.String(32)),
        sa.Column("available_at", sa.DateTime(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("receipts", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["user_id", "conversation_id"], ["chat_conversations.user_id", "chat_conversations.id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_coach_settlement_due", TABLE, ["trigger", "status", "available_at"])


def downgrade() -> None:
    if sa.inspect(op.get_bind()).has_table('coach_lesson_wakeups'):
        op.drop_table('coach_lesson_wakeups')
    if sa.inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
