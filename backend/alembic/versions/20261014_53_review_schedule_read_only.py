"""LP1/LP3: archive unread legacy chapter reviews, backfill old wrong-question reviews.

Revision ID: 20261014_53
Revises: 20261014_52

This is a data-only, one-time migration. Subsequent review GET requests must
NEVER create schedules, events, or any other database records.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_53"
down_revision = "20261014_52"
branch_labels = None
depends_on = None


def upgrade():
    # The old GET review endpoint created records for chapters not yet studied.
    # Archive only untouched, unreviewed chapter schedules with zero direct
    # learning evidence. A completed task OR any recorded study session proves
    # that the chapter was encountered; preserve existing spaced-repetition state.
    op.execute(sa.text("""
        UPDATE review_schedule
           SET is_archived = TRUE
         WHERE item_type = 'chapter'
           AND status = 'pending'
           AND is_archived = FALSE
           AND COALESCE(repetitions, 0) = 0
           AND last_quality IS NULL
           AND NOT EXISTS (
               SELECT 1 FROM chapters ch
               JOIN materials m ON m.id = ch.material_id
               JOIN tasks t ON t.chapter_id = ch.id AND t.status = 'completed'
               JOIN goals g ON g.id = t.goal_id
                WHERE ch.id = review_schedule.item_id
                  AND m.user_id = review_schedule.user_id
                  AND g.user_id = review_schedule.user_id
           )
           AND NOT EXISTS (
               SELECT 1 FROM study_sessions ss
                WHERE ss.chapter_id = review_schedule.item_id
                  AND ss.user_id = review_schedule.user_id
           )
    """))
    # Old wrong questions already represent an actual failed recall. They were
    # scheduled lazily by GET; migrate them once so reads become pure.
    op.execute(sa.text("""
        INSERT INTO review_schedule (
            user_id, item_type, item_id, scheduled_date,
            interval_days, ease_factor, repetitions, status, is_archived
        )
        SELECT w.user_id, 'question', w.id,
               COALESCE(w.next_review_at, CURRENT_TIMESTAMP),
               1, 250, COALESCE(w.review_count, 0), 'pending', FALSE
          FROM wrong_questions w
         WHERE NOT EXISTS (
             SELECT 1 FROM review_schedule r
              WHERE r.user_id = w.user_id
                AND r.item_type = 'question'
                AND r.item_id = w.id
         )
    """))


def downgrade():
    # Never reactivate unknown historical phantoms or erase genuine reviews
    # based on heuristics. The migration is deliberately non-reversible.
    pass
