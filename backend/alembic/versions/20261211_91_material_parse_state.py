"""materials.parse_*: background parse state machine and retry metadata

Revision ID: 20261211_91
Revises: 20261211_90
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_91"
down_revision = "20261211_90"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("materials") as batch_op:
        batch_op.add_column(sa.Column("parse_error", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "parse_attempts",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            )
        )
        batch_op.add_column(sa.Column("parse_started_at", sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table("materials") as batch_op:
        batch_op.drop_column("parse_started_at")
        batch_op.drop_column("parse_attempts")
        batch_op.drop_column("parse_error")
