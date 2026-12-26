"""index retailer SKUs by retailer and name for ordered product lists

Revision ID: b6c7d8e9f0a1
Revises: a5b6c7d8e9f0
Create Date: 2026-12-27 10:15:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "b6c7d8e9f0a1"
down_revision: Union[str, None] = "a5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_retailer_skus_retailer_id_name",
        "retailer_skus",
        ["retailer_id", "name"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_retailer_skus_retailer_id_name",
        table_name="retailer_skus",
    )
