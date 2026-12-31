"""20261217_102 之后：给书签/高亮/批注加跨视图定位字段。

阅读器有三种渲染视图（文字重排、PDF 画布、EPUB iframe），字符偏移只在
文字重排里成立。locator 存 JSON 字符串：
  EPUB  {"v":1,"k":"epub","s":<spine>,"c":"epubcfi(...)" ,"f":<0..1>}
  PDF   {"v":1,"k":"pdf","p":<page>,"r":[[x,y,w,h],...]}  // 归一化 0..1
老记录为 NULL，前端按原字符偏移逻辑处理。

Revision ID: 20261218_103_reader_locator
Revises: 20261217_102
"""
from alembic import op
import sqlalchemy as sa

revision = "20261218_103_reader_locator"
down_revision = "20261217_102"
branch_labels = None
depends_on = None

TABLES = ("material_bookmarks", "material_highlights", "material_annotations", "material_reading_progress")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("locator", sa.Text(), nullable=True,
                                       comment="跨视图定位（JSON）：EPUB CFI/spine 或 PDF 页码+归一化矩形"))


def downgrade() -> None:
    for table in TABLES:
        op.drop_column(table, "locator")
