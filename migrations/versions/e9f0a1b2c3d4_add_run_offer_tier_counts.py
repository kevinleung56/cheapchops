"""add catalogue/tracked/manual offer counts to ingestion runs

Revision ID: e9f0a1b2c3d4
Revises: c7d8e9f0a1b2
Create Date: 2026-12-29 12:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "c7d8e9f0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for column in (
        "catalogue_offer_count",
        "tracked_offer_count",
        "manual_offer_count",
    ):
        op.add_column(
            "ingestion_runs",
            sa.Column(column, sa.Integer(), nullable=False, server_default="0"),
        )
        op.alter_column("ingestion_runs", column, server_default=None)


def downgrade() -> None:
    for column in (
        "manual_offer_count",
        "tracked_offer_count",
        "catalogue_offer_count",
    ):
        op.drop_column("ingestion_runs", column)
