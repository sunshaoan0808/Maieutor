"""chapters.lesson_json: 课时包（本课目标/要点/术语/小结）

Revision ID: 20261211_89
Revises: 20261210_88
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_89"
down_revision = "20261210_88"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("chapters") as batch_op:
        batch_op.add_column(sa.Column("lesson_json", sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table("chapters") as batch_op:
        batch_op.drop_column("lesson_json")
