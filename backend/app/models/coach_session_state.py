"""Private, conversation-local coach state and replayable tool batches."""
from sqlalchemy import JSON, Column, ForeignKeyConstraint, Integer, String, UniqueConstraint

from app.database import Base


def _owner_fk():
    return ForeignKeyConstraint(
        ['user_id', 'conversation_id'], ['chat_conversations.user_id', 'chat_conversations.id'],
        ondelete='CASCADE',
    )


class CoachSessionState(Base):
    __tablename__ = 'coach_session_states'
    __table_args__ = (_owner_fk(),)

    user_id = Column(Integer, primary_key=True)
    conversation_id = Column(Integer, primary_key=True)
    revision = Column(Integer, nullable=False)
    focus = Column(JSON, nullable=False)
    observations = Column(JSON, nullable=False)  # keyed by stable item ID


class CoachSessionBatch(Base):
    """One immutable, ordered set of operations per tool call; null result = staged."""
    __tablename__ = 'coach_session_batches'
    __table_args__ = (
        _owner_fk(),
        ForeignKeyConstraint(
            ['conversation_id', 'user_message_id'], ['chat_messages.conversation_id', 'chat_messages.id'],
            ondelete='CASCADE',
        ),
        UniqueConstraint('user_id', 'conversation_id', 'turn_id', 'call_id', name='uq_coach_session_call'),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)
    conversation_id = Column(Integer, nullable=False)
    user_message_id = Column(Integer, nullable=False)
    turn_id = Column(String(36), nullable=False)
    call_id = Column(String(128), nullable=False)
    base_revision = Column(Integer, nullable=False)
    operations = Column(JSON, nullable=False)
    receipt = Column(JSON, nullable=False)
    result = Column(JSON(none_as_null=True))
