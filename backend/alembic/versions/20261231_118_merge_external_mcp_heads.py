"""merge upstream external mcp branch

Revision ID: 20261231_118
Revises: 20261226_117, 20261229_115
Create Date: 2026-12-31
"""
from typing import Sequence, Union


revision: str = "20261231_118"
down_revision: Union[str, Sequence[str], None] = ("20261226_117", "20261229_115")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
