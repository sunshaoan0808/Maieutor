"""fork: 错题/卡片溯源与误判移出所需列

Revision ID: 20261211_96
Revises: 20261210_95

上游 v2.3.0 的“溯源原对话 / 标为误判并移出”依赖 conversation 溯源与 retracted_at
列，这些列在上游分散在后续若干次迁移里。我们只摘取了自动归类模块，故在此一次性补齐。
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_96"
down_revision = "20261210_95"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("anki_cards", sa.Column("chapter_id", sa.Integer(), nullable=True))
    op.add_column("anki_cards", sa.Column("concept_id", sa.Integer(), nullable=True))
    op.add_column("anki_cards", sa.Column("source_conversation_id", sa.Integer(), nullable=True))
    op.add_column("anki_cards", sa.Column("evidence_message_ids", sa.JSON(), nullable=True))
    op.add_column("anki_cards", sa.Column("retracted_at", sa.DateTime(), nullable=True))
    op.create_index("ix_anki_cards_chapter_id", "anki_cards", ["chapter_id"])
    op.create_index("ix_anki_cards_concept_id", "anki_cards", ["concept_id"])
    op.create_index("ix_anki_cards_source_conversation_id", "anki_cards", ["source_conversation_id"])
    op.create_index("ix_anki_cards_retracted_at", "anki_cards", ["retracted_at"])

    op.add_column("wrong_questions", sa.Column("source_conversation_id", sa.Integer(), nullable=True))
    op.add_column("wrong_questions", sa.Column("evidence_message_ids", sa.JSON(), nullable=True))
    op.add_column("wrong_questions", sa.Column("retracted_at", sa.DateTime(), nullable=True))
    op.create_index("ix_wrong_questions_source_conversation_id", "wrong_questions", ["source_conversation_id"])
    op.create_index("ix_wrong_questions_retracted_at", "wrong_questions", ["retracted_at"])


def downgrade() -> None:
    def existing(table: str) -> tuple[set[str], set[str]]:
        insp = sa.inspect(op.get_bind())
        return ({c["name"] for c in insp.get_columns(table)},
                {i["name"] for i in insp.get_indexes(table)})

    cols, idx = existing("wrong_questions")
    with op.batch_alter_table("wrong_questions") as batch:
        for index in ("ix_wrong_questions_retracted_at",
                      "ix_wrong_questions_source_conversation_id"):
            if index in idx:
                batch.drop_index(index)
        for col in ("retracted_at", "evidence_message_ids", "source_conversation_id"):
            if col in cols:
                batch.drop_column(col)

    cols, idx = existing("anki_cards")
    with op.batch_alter_table("anki_cards") as batch:
        for index in (
            "ix_anki_cards_retracted_at",
            "ix_anki_cards_source_conversation_id",
            "ix_anki_cards_chapter_id",
            "ix_anki_cards_concept_id",
        ):
            if index in idx:
                batch.drop_index(index)
        for col in (
            "retracted_at",
            "evidence_message_ids",
            "source_conversation_id",
            "concept_id",
            "chapter_id",
        ):
            if col in cols:
                batch.drop_column(col)
