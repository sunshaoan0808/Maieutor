"""A06: one active StudySession per user, last activity and close reason.

Revision ID: 20261014_56
Revises: 20261014_55
"""
from __future__ import annotations

from datetime import timedelta

from alembic import op
import sqlalchemy as sa

from app.utils.utc import utc_now_db


revision = "20261014_56"
down_revision = "20261014_55"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("study_sessions", sa.Column("last_active_at", sa.DateTime(), nullable=True))
    op.add_column("study_sessions", sa.Column("end_reason", sa.String(20), nullable=True))
    connection = op.get_bind()
    connection.execute(sa.text("""
        UPDATE study_sessions
           SET last_active_at = COALESCE(started_at, created_at)
         WHERE last_active_at IS NULL
    """))

    # Resolve legacy multi-active rows *before* enforcing one-active-user.
    active = connection.execute(sa.text("""
        SELECT id, user_id, started_at
          FROM study_sessions
         WHERE ended_at IS NULL
         ORDER BY user_id, started_at DESC, id DESC
    """)).all()
    seen_users: set[int] = set()
    for record_id, user_id, started_at in active:
        user_id = int(user_id)
        if user_id in seen_users:
            connection.execute(sa.text("""
                UPDATE study_sessions
                   SET ended_at = COALESCE(last_active_at, started_at, created_at),
                       end_reason = 'switched'
                 WHERE id = :id AND ended_at IS NULL
            """), {"id": record_id})
        else:
            seen_users.add(user_id)

    # Historical abandoned sessions must not appear active after deployment.
    threshold = utc_now_db() - timedelta(hours=3)
    connection.execute(sa.text("""
        UPDATE study_sessions
           SET ended_at = COALESCE(last_active_at, started_at, created_at),
               end_reason = 'timeout'
         WHERE ended_at IS NULL
           AND COALESCE(last_active_at, started_at, created_at) < :cutoff
    """), {"cutoff": threshold})

    op.create_index(
        "uq_study_session_active_user", "study_sessions", ["user_id"],
        unique=True, sqlite_where=sa.text("ended_at IS NULL"),
        postgresql_where=sa.text("ended_at IS NULL"),
    )


def downgrade():
    op.drop_index("uq_study_session_active_user", table_name="study_sessions")
    op.drop_column("study_sessions", "end_reason")
    op.drop_column("study_sessions", "last_active_at")
