"""Remove raw Coach feedback events from long-term memory.

Coach feedback already lives in learning_events and coach_skill_stats. These
rows duplicated transient event payloads into user_memories, where the long-term
memory UI treated them as durable user facts.
"""
from alembic import op

revision = "20260929_33"
down_revision = "20260929_32"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        DELETE FROM user_memories
        WHERE category = 'coach_feedback'
          AND memory_type = 'episodic'
          AND memory_key LIKE 'coach_feedback_%'
        """
    )


def downgrade():
    # Raw feedback events remain available in learning_events, but the deleted
    # duplicate UserMemory rows cannot be losslessly reconstructed here.
    pass
