"""Keep the migrated trigram index, ORM metadata and SQLite DDL in agreement."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_mock_engine

from app.database import schema_object_applies_to_dialect
from app.models.retrieval import RetrievalProjectionChunk


def _create_statements(dialect):
    statements = []
    engine = create_mock_engine(
        f"{dialect}://",
        lambda sql, *args, **kwargs: statements.append(str(sql.compile(dialect=engine.dialect)).strip()),
    )
    RetrievalProjectionChunk.__table__.create(engine, checkfirst=False)
    return statements


def test_postgres_metadata_installs_pg_trgm_before_creating_its_gin_index():
    statements = _create_statements("postgresql")
    extension = "CREATE EXTENSION IF NOT EXISTS pg_trgm"
    index = (
        "CREATE INDEX ix_retrieval_projection_chunks_text_trgm "
        "ON retrieval_projection_chunks USING gin (text gin_trgm_ops)"
    )
    assert extension in statements
    assert index in statements
    table_position = next(i for i, sql in enumerate(statements) if sql.startswith("CREATE TABLE "))
    assert statements.index(extension) < table_position < statements.index(index)


def test_sqlite_metadata_does_not_create_postgres_only_extension_or_index():
    statements = _create_statements("sqlite")
    assert any("ix_retrieval_projection_chunks_user_source" in sql for sql in statements)
    assert not any("pg_trgm" in sql or "text_trgm" in sql for sql in statements)


def test_schema_comparison_excludes_only_the_dialect_specific_metadata():
    indexes = {index.name: index for index in RetrievalProjectionChunk.__table__.indexes}
    trigram = indexes["ix_retrieval_projection_chunks_text_trgm"]
    ordinary = indexes["ix_retrieval_projection_chunks_user_source"]
    assert schema_object_applies_to_dialect(trigram, "postgresql")
    assert not schema_object_applies_to_dialect(trigram, "sqlite")
    assert schema_object_applies_to_dialect(ordinary, "sqlite")
    assert schema_object_applies_to_dialect(ordinary, "postgresql")


def test_migration_85_and_metadata_declare_the_same_postgres_index():
    path = (
        Path(__file__).resolve().parents[1] / "alembic" / "versions"
        / "20261127_85_pg_trgm_retrieval_chunks_gin.py"
    )
    spec = importlib.util.spec_from_file_location("retrieval_trigram_migration_contract", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    migrated = []
    with patch.object(
        migration.op, "get_bind", return_value=SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
    ), patch.object(migration.op, "execute", side_effect=migrated.append):
        migration.upgrade()
    statements = _create_statements("postgresql")
    assert migrated[0] == "CREATE EXTENSION IF NOT EXISTS pg_trgm"
    assert migrated[0] in statements
    assert migrated[1].replace(" IF NOT EXISTS", "") in statements
