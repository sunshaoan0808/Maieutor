"""Routine proactivity levels; preserve existing users' opt-in.
Revision ID: 20261111_66
Revises: 20261111_65
"""
from alembic import op
import sqlalchemy as sa

revision = "20261111_66"
down_revision = "20261111_65"
branch_labels = None
depends_on = None


def _owner_delete_action(action):
    """Rows seeded for old users must not prevent deleting their account."""
    bind = op.get_bind()
    foreign_keys = sa.inspect(bind).get_foreign_keys("coach_preferences")
    owner = next((fk for fk in foreign_keys if fk["constrained_columns"] == ["user_id"]
                  and fk["referred_table"] == "users"), None)
    if owner is None:
        return
    name = owner["name"] or "fk_coach_preferences_user_id_users"
    naming = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}
    with op.batch_alter_table("coach_preferences", naming_convention=naming) as batch:
        batch.drop_constraint(name, type_="foreignkey")
        batch.create_foreign_key(name, "users", ["user_id"], ["id"], ondelete=action)


def upgrade():
    _owner_delete_action("CASCADE")
    op.add_column("coach_preferences", sa.Column("proactivity_level", sa.String(10), nullable=False, server_default="quiet"))
    op.add_column("coach_preferences", sa.Column("ai_judgement_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("coach_preferences", sa.Column("proactivity_onboarded", sa.Boolean(), nullable=False, server_default=sa.false()))
    bind = op.get_bind()
    # Users without a preference row are existing users too. Seed their quiet
    # choice so reopening onboarding never silently opts them in.
    bind.execute(sa.text("""
        INSERT INTO coach_preferences
        (user_id, enabled, proactive_enabled, desktop_notifications_enabled,
         max_nudges_per_day, min_minutes_between_nudges, allowed_channels, disabled_skill_ids,
         proactive_failure_count, proactivity_level, ai_judgement_enabled, proactivity_onboarded)
        SELECT id, true, false, false, 3, 60, '["chat_inline","in_app_nudge","agent_panel"]', '[]',
               0, 'quiet', true, true FROM users
        WHERE id NOT IN (SELECT user_id FROM coach_preferences)
    """))
    bind.execute(sa.text("""
        UPDATE coach_preferences
        SET proactivity_level = CASE WHEN proactive_enabled THEN 'medium' ELSE 'quiet' END,
            max_nudges_per_day = CASE WHEN NOT proactive_enabled THEN 0
                                     WHEN max_nudges_per_day > 3 THEN 3
                                     WHEN max_nudges_per_day < 1 THEN 1 ELSE max_nudges_per_day END,
            proactivity_onboarded = true, proactive_next_evaluate_at = NULL
    """))


def downgrade():
    _owner_delete_action(None)
    op.drop_column("coach_preferences", "proactivity_onboarded")
    op.drop_column("coach_preferences", "ai_judgement_enabled")
    op.drop_column("coach_preferences", "proactivity_level")
