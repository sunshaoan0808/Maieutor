"""reader_state: 给进度/书签/批注加原文兜底锚点

offset 遇到正文重新解析就会失效，所以给三张表补上 quote + prefix/suffix +
content_hash（参考 Readium/W3C TextQuote 的多信号定位思路，自行实现）。

Revision ID: 20261211_93
Revises: 20261211_92
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_93"
down_revision = "20261211_92"
branch_labels = None
depends_on = None

PROGRESS = "material_reading_progress"
BOOKMARKS = "material_bookmarks"
ANNOTATIONS = "material_annotations"


def upgrade():
    # 阅读进度：停驻处片段 + 正文指纹 + 设备标识
    op.add_column(PROGRESS, sa.Column("quote", sa.Text(), nullable=True))
    op.add_column(PROGRESS, sa.Column("quote_prefix", sa.String(length=80), nullable=True))
    op.add_column(PROGRESS, sa.Column("quote_suffix", sa.String(length=80), nullable=True))
    op.add_column(PROGRESS, sa.Column("content_hash", sa.String(length=40), nullable=True))
    op.add_column(PROGRESS, sa.Column("device_id", sa.String(length=64), nullable=True))

    # 书签：片段锚点 + 章节标题
    op.add_column(BOOKMARKS, sa.Column("chapter_title", sa.String(length=200), nullable=True))
    op.add_column(BOOKMARKS, sa.Column("quote", sa.Text(), nullable=True))
    op.add_column(BOOKMARKS, sa.Column("quote_prefix", sa.String(length=80), nullable=True))
    op.add_column(BOOKMARKS, sa.Column("quote_suffix", sa.String(length=80), nullable=True))
    op.add_column(BOOKMARKS, sa.Column("content_hash", sa.String(length=40), nullable=True))

    # 批注：摘录前后文 + 章节标题 + 正文指纹
    op.add_column(ANNOTATIONS, sa.Column("chapter_title", sa.String(length=200), nullable=True))
    op.add_column(ANNOTATIONS, sa.Column("quote_prefix", sa.String(length=80), nullable=True))
    op.add_column(ANNOTATIONS, sa.Column("quote_suffix", sa.String(length=80), nullable=True))
    op.add_column(ANNOTATIONS, sa.Column("content_hash", sa.String(length=40), nullable=True))


def downgrade():
    op.drop_column(ANNOTATIONS, "content_hash")
    op.drop_column(ANNOTATIONS, "quote_suffix")
    op.drop_column(ANNOTATIONS, "quote_prefix")
    op.drop_column(ANNOTATIONS, "chapter_title")

    op.drop_column(BOOKMARKS, "content_hash")
    op.drop_column(BOOKMARKS, "quote_suffix")
    op.drop_column(BOOKMARKS, "quote_prefix")
    op.drop_column(BOOKMARKS, "quote")
    op.drop_column(BOOKMARKS, "chapter_title")

    op.drop_column(PROGRESS, "device_id")
    op.drop_column(PROGRESS, "content_hash")
    op.drop_column(PROGRESS, "quote_suffix")
    op.drop_column(PROGRESS, "quote_prefix")
    op.drop_column(PROGRESS, "quote")
