"""Chapter preparation queue, lazy chapter columns and chapter-scoped retrieval.

Ports upstream phase2 (20261209_89), scanned-OCR doc role columns and
20261211_99 (chapter prep queue) into a single local revision chained onto
20261211_96.  Tables/columns that only serve upstream's OCR-cache and
folder-mindmap features are intentionally omitted: no code path we ship reads
them, and shipping empty migrations would only widen the drift surface.

Revision ID: 20261212_97
Revises: 20261211_96
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_97"
down_revision = "20261211_96"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("chapters") as batch:
        batch.add_column(sa.Column("page_start", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("page_end", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("content_status", sa.String(20), nullable=False, server_default="ready")
        )
        batch.add_column(sa.Column("prepared_content_hash", sa.String(64), nullable=True))
        batch.add_column(sa.Column("mindmap_source", sa.Text(), nullable=True))
        batch.add_column(sa.Column("mindmap_updated_at", sa.DateTime(), nullable=True))

    with op.batch_alter_table("materials") as batch:
        batch.add_column(
            sa.Column("outline_status", sa.String(20), nullable=False, server_default="pending")
        )
        batch.add_column(
            sa.Column("doc_role", sa.String(24), nullable=False, server_default="textbook")
        )
        batch.add_column(
            sa.Column("doc_role_source", sa.String(16), nullable=False, server_default="auto")
        )
        batch.add_column(sa.Column("page_count", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("pdf_text_layer", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("book_mindmap_source", sa.Text(), nullable=True))
        batch.add_column(sa.Column("dynamic_roadmap_json", sa.Text(), nullable=True))
        batch.create_index("ix_materials_doc_role", ["doc_role"])

    op.create_table(
        "chapter_prep_jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "material_id",
            sa.Integer(),
            sa.ForeignKey("materials.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "chapter_id",
            sa.Integer(),
            sa.ForeignKey("chapters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(24), nullable=False, server_default="prepare"),
        sa.Column("priority", sa.SmallInteger(), nullable=False, server_default="50"),
        sa.Column("sequence_hint", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="queued"),
        sa.Column("lease_owner", sa.String(120), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("available_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("material_id", "chapter_id", "stage", name="uq_chapter_prep_job_stage"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ready', 'failed', 'cancelled')",
            name="ck_chapter_prep_job_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_chapter_prep_job_attempts"),
    )
    op.create_index("ix_chapter_prep_jobs_material_id", "chapter_prep_jobs", ["material_id"])
    op.create_index("ix_chapter_prep_jobs_chapter_id", "chapter_prep_jobs", ["chapter_id"])
    op.create_index(
        "ix_chapter_prep_claim",
        "chapter_prep_jobs",
        ["status", "priority", "sequence_hint", "available_at"],
    )
    op.create_index(
        "ix_chapter_prep_lease", "chapter_prep_jobs", ["status", "lease_expires_at"]
    )

    with op.batch_alter_table("chat_conversations") as batch:
        batch.add_column(sa.Column("material_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("chapter_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_chat_conversation_material", "materials", ["material_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_chat_conversation_chapter", "chapters", ["chapter_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_chat_conversations_material_id", ["material_id"])
        batch.create_index("ix_chat_conversations_chapter_id", ["chapter_id"])

    # batch_alter_table rebuilds the table on SQLite, so the FK lands there too.
    with op.batch_alter_table("retrieval_projection_chunks") as batch:
        batch.add_column(sa.Column("chapter_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("page_start", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("page_end", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_retrieval_chunk_chapter", "chapters", ["chapter_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index(
            "ix_retrieval_chunks_projection_chapter", ["projection_id", "chapter_id"]
        )


def _fk_name(table: str, constrained: list[str]) -> str | None:
    """Return the real FK name; models declare unnamed FKs, so tests build them bare."""
    for fk in sa.inspect(op.get_bind()).get_foreign_keys(table):
        if list(fk.get("constrained_columns") or []) == constrained:
            return fk.get("name")
    return None


def downgrade() -> None:
    def has_index(table: str, name: str) -> bool:
        return name in {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}

    def columns(table: str) -> set[str]:
        return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}

    chat_cols, chunk_cols, mat_cols, chap_cols = (
        columns("chat_conversations"),
        columns("retrieval_projection_chunks"),
        columns("materials"),
        columns("chapters"),
    )
    with op.batch_alter_table("chat_conversations") as batch:
        for index in ("ix_chat_conversations_chapter_id", "ix_chat_conversations_material_id"):
            if has_index("chat_conversations", index):
                batch.drop_index(index)
        name = _fk_name("chat_conversations", ["chapter_id"])
        if name:
            batch.drop_constraint(name, type_="foreignkey")
        name = _fk_name("chat_conversations", ["material_id"])
        if name:
            batch.drop_constraint(name, type_="foreignkey")
        if "chapter_id" in chat_cols:
            batch.drop_column("chapter_id")
        if "material_id" in chat_cols:
            batch.drop_column("material_id")
    with op.batch_alter_table("retrieval_projection_chunks") as batch:
        if has_index("retrieval_projection_chunks", "ix_retrieval_chunks_projection_chapter"):
            batch.drop_index("ix_retrieval_chunks_projection_chapter")
        name = _fk_name("retrieval_projection_chunks", ["chapter_id"])
        if name:
            batch.drop_constraint(name, type_="foreignkey")
        for col in ("page_end", "page_start", "chapter_id"):
            if col in chunk_cols:
                batch.drop_column(col)
    if "chapter_prep_jobs" in set(sa.inspect(op.get_bind()).get_table_names()):
        op.drop_table("chapter_prep_jobs")
    with op.batch_alter_table("materials") as batch:
        if has_index("materials", "ix_materials_doc_role"):
            batch.drop_index("ix_materials_doc_role")
        for col in (
            "dynamic_roadmap_json",
            "book_mindmap_source",
            "pdf_text_layer",
            "page_count",
            "doc_role_source",
            "doc_role",
            "outline_status",
        ):
            if col in mat_cols:
                batch.drop_column(col)
    with op.batch_alter_table("chapters") as batch:
        for col in (
            "mindmap_updated_at",
            "mindmap_source",
            "prepared_content_hash",
            "content_status",
            "page_end",
            "page_start",
        ):
            if col in chap_cols:
                batch.drop_column(col)
