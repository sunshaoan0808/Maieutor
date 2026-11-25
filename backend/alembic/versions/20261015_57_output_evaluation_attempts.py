"""A02: owned, replayable output evaluations with source snapshots.

Revision ID: 20261015_57
Revises: 20261014_56
"""
from alembic import op
import sqlalchemy as sa

revision = "20261015_57"
down_revision = "20261014_56"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    # Conflicting ownership is corruption, never an orphan eligible for cleanup.
    conflicts = connection.execute(sa.text("""
        SELECT COUNT(*) FROM output_evaluations e
        LEFT JOIN tasks t ON t.id=e.task_id LEFT JOIN goals g ON g.id=t.goal_id
        LEFT JOIN materials m ON m.id=e.material_id
        WHERE (g.user_id IS NOT NULL AND m.user_id IS NOT NULL AND g.user_id <> m.user_id)
           OR (e.user_id IS NOT NULL AND g.user_id IS NOT NULL AND e.user_id <> g.user_id)
           OR (e.user_id IS NOT NULL AND m.user_id IS NOT NULL AND e.user_id <> m.user_id)
    """)).scalar_one()
    if conflicts:
        raise RuntimeError(f"A02: {conflicts} cross-user output evaluations require repair")
    # U3 introduced user_id; §2.1 explicitly removes truly ownerless history.
    connection.execute(sa.text("""
        UPDATE output_evaluations SET user_id = COALESCE(
            (SELECT goals.user_id FROM tasks JOIN goals ON goals.id = tasks.goal_id
             WHERE tasks.id = output_evaluations.task_id),
            (SELECT materials.user_id FROM materials
             WHERE materials.id = output_evaluations.material_id))
        WHERE user_id IS NULL
    """))
    removed = connection.execute(sa.text(
        "DELETE FROM output_evaluations WHERE user_id IS NULL"
    )).rowcount
    print(f"A02: removed {removed} orphan output evaluations")
    # batch_alter_table rebuilds SQLite and emits normal ALTER on PostgreSQL.
    with op.batch_alter_table("output_evaluations") as batch:
        batch.alter_column("user_id", existing_type=sa.Integer(), nullable=False)
        batch.add_column(sa.Column("attempt_id", sa.String(36)))
        batch.add_column(sa.Column("request_fingerprint", sa.String(64)))
        batch.add_column(sa.Column("chapter_id", sa.Integer()))
        batch.add_column(sa.Column("study_session_id", sa.Integer()))
        batch.add_column(sa.Column("output_text", sa.Text()))
        batch.add_column(sa.Column("rubric", sa.String(1000)))
        batch.add_column(sa.Column("grounding", sa.String(20)))
        batch.add_column(sa.Column("source_ref", sa.JSON()))
        batch.add_column(sa.Column("evaluator", sa.JSON()))
        batch.add_column(sa.Column("passed", sa.Boolean()))
        batch.add_column(sa.Column("completed_task", sa.Boolean()))
        batch.add_column(sa.Column("concept_results", sa.JSON()))
        batch.add_column(sa.Column("mastery_before", sa.Float()))
        batch.add_column(sa.Column("mastery_after", sa.Float()))
        batch.add_column(sa.Column("assessment_meta", sa.JSON()))
        batch.create_foreign_key("fk_output_evaluation_chapter", "chapters",
                                 ["chapter_id"], ["id"], ondelete="SET NULL")
        batch.create_foreign_key("fk_output_evaluation_session", "study_sessions",
                                 ["study_session_id"], ["id"], ondelete="SET NULL")
        batch.create_unique_constraint("uq_output_evaluation_user_attempt",
                                       ["user_id", "attempt_id"])
        batch.create_index("ix_output_evaluations_study_session_id", ["study_session_id"])
    connection.execute(sa.text("UPDATE output_evaluations SET passed = (score >= 80)"))


def downgrade():
    with op.batch_alter_table("output_evaluations") as batch:
        batch.drop_index("ix_output_evaluations_study_session_id")
        batch.drop_constraint("uq_output_evaluation_user_attempt", type_="unique")
        batch.drop_constraint("fk_output_evaluation_session", type_="foreignkey")
        batch.drop_constraint("fk_output_evaluation_chapter", type_="foreignkey")
        for name in ("assessment_meta", "mastery_after", "mastery_before",
                     "concept_results", "completed_task", "passed", "evaluator",
                     "source_ref", "grounding", "rubric", "output_text",
                     "study_session_id", "chapter_id", "request_fingerprint", "attempt_id"):
            batch.drop_column(name)
        batch.alter_column("user_id", existing_type=sa.Integer(), nullable=True)
