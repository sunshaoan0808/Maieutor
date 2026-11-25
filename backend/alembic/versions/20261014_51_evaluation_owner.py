"""U3 owner backfill for output evaluations orphaned by SET NULL references.

Revision ID: 20261014_51
Revises: 20261014_50
"""
from alembic import op
import sqlalchemy as sa

revision = "20261014_51"
down_revision = "20261014_50"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    # Cross-user references are never silently assigned to one side.
    cross = conn.execute(sa.text("""
        SELECT e.id
          FROM output_evaluations e
          JOIN tasks t ON t.id = e.task_id
          JOIN goals g ON g.id = t.goal_id
          JOIN materials m ON m.id = e.material_id
         WHERE g.user_id <> m.user_id
         ORDER BY e.id LIMIT 20
    """)).scalars().all()
    if cross:
        raise RuntimeError(
            "U3 cross-user output evaluations; resolve explicitly before migration: "
            + ",".join(map(str, cross))
        )
    if conn.dialect.name == "sqlite":
        op.execute("ALTER TABLE output_evaluations ADD COLUMN user_id INTEGER REFERENCES users(id)")
    else:
        op.add_column(
            "output_evaluations",
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        )
    conn.execute(sa.text("""
        UPDATE output_evaluations SET user_id = COALESCE(
          (SELECT g.user_id FROM tasks t JOIN goals g ON t.goal_id=g.id
           WHERE t.id=output_evaluations.task_id),
          (SELECT m.user_id FROM materials m WHERE m.id=output_evaluations.material_id)
        )
    """))
    # Historical records with BOTH parents detached remain unresolved.
    # They must be reported and adjudicated, not associated with a random user.
    op.create_index("ix_output_evaluations_user_id", "output_evaluations", ["user_id"])


def downgrade():
    op.drop_index("ix_output_evaluations_user_id", table_name="output_evaluations")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("output_evaluations", naming_convention={
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
        }) as batch:
            batch.drop_constraint("fk_output_evaluations_user_id_users", type_="foreignkey")
            batch.drop_column("user_id")
    else:
        op.drop_column("output_evaluations", "user_id")
