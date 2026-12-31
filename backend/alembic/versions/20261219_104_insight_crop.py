"""问答洞见落库 + PDF 页级裁边数据。

insight：对标 open-notebook 的 SourceInsight，把有价值的问答结论沉淀成
一行（问题/答案/出处页码），按 (user_id, digest) 幂等去重。

page_crop_json：PDF 每页正文包围盒（归一化 0..1），前端据此裁掉白边并
放大正文；解析期算一次，读取时零成本。

Revision ID: 20261219_104_insight_crop
Revises: 20261218_103_reader_locator
"""
from alembic import op
import sqlalchemy as sa

revision = "20261219_104_insight_crop"
down_revision = "20261218_103_reader_locator"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "material_insights",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="所属用户"),
        sa.Column("material_id", sa.Integer(), nullable=False, comment="所属资料"),
        sa.Column("chapter_id", sa.Integer(), nullable=True, comment="所属章节"),
        sa.Column("kind", sa.String(length=16), server_default="qa", nullable=False,
                  comment="来源: qa（对话）/ manual（手动沉淀）"),
        sa.Column("question", sa.Text(), nullable=True, comment="对应问题，手动沉淀可为空"),
        sa.Column("answer", sa.Text(), nullable=False, comment="结论正文"),
        sa.Column("pages", sa.Text(), nullable=True, comment="引用页码 JSON 数组，如 [254,255]"),
        sa.Column("conversation_id", sa.Integer(), nullable=True, comment="来源对话 ID（可为空）"),
        sa.Column("digest", sa.String(length=64), nullable=False, comment="问题+答案摘要，用于幂等去重"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False,
                  comment="创建时间"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["material_id"], ["materials.id"]),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "digest", name="uq_material_insights_user_digest"),
    )
    op.create_index("ix_material_insights_user_id", "material_insights", ["user_id"])
    op.create_index("ix_material_insights_material_id", "material_insights", ["material_id"])

    op.add_column(
        "materials",
        sa.Column(
            "page_crop_json",
            sa.Text(),
            nullable=True,
            comment="PDF 每页正文包围盒（归一化 0..1）JSON，用于阅读器自动裁边",
        ),
    )


def downgrade() -> None:
    op.drop_column("materials", "page_crop_json")
    op.drop_index("ix_material_insights_material_id", table_name="material_insights")
    op.drop_index("ix_material_insights_user_id", table_name="material_insights")
    op.drop_table("material_insights")
