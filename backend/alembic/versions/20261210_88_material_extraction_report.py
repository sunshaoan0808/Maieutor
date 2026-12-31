"""materials.extraction_report: 解析体检报告（坏字率/图像页/字体嵌入）

Revision ID: 20261210_88
Revises: 20261206_87
"""
from alembic import op
import sqlalchemy as sa

revision = "20261210_88"
down_revision = "20261206_87"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("materials") as batch_op:
        batch_op.add_column(sa.Column("extraction_report", sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table("materials") as batch_op:
        batch_op.drop_column("extraction_report")
