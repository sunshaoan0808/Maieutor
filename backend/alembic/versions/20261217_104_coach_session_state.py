"""Conversation-local coach state and staged tool batches."""
from alembic import op
import sqlalchemy as sa

revision = '20261217_104'
down_revision = '20261213_103'
branch_labels = None
depends_on = None


def _owner_fk():
    return sa.ForeignKeyConstraint(
        ['user_id', 'conversation_id'], ['chat_conversations.user_id', 'chat_conversations.id'],
        ondelete='CASCADE',
    )


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table('coach_session_states'):
        op.create_table(
            'coach_session_states',
            sa.Column('user_id', sa.Integer(), primary_key=True),
            sa.Column('conversation_id', sa.Integer(), primary_key=True),
            sa.Column('revision', sa.Integer(), nullable=False),
            sa.Column('focus', sa.JSON(), nullable=False),
            sa.Column('observations', sa.JSON(), nullable=False),
            _owner_fk(),
        )
    if not inspector.has_table('coach_session_batches'):
        op.create_table(
            'coach_session_batches',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('conversation_id', sa.Integer(), nullable=False),
            sa.Column('user_message_id', sa.Integer(), nullable=False),
            sa.Column('turn_id', sa.String(36), nullable=False),
            sa.Column('call_id', sa.String(128), nullable=False),
            sa.Column('base_revision', sa.Integer(), nullable=False),
            sa.Column('operations', sa.JSON(), nullable=False),
            sa.Column('receipt', sa.JSON(), nullable=False),
            sa.Column('result', sa.JSON(none_as_null=True)),
            _owner_fk(),
            sa.ForeignKeyConstraint(
                ['conversation_id', 'user_message_id'], ['chat_messages.conversation_id', 'chat_messages.id'],
                ondelete='CASCADE',
            ),
            sa.UniqueConstraint('user_id', 'conversation_id', 'turn_id', 'call_id', name='uq_coach_session_call'),
        )


def downgrade() -> None:
    for table in ('coach_session_batches', 'coach_session_states'):
        if sa.inspect(op.get_bind()).has_table(table):
            op.drop_table(table)
