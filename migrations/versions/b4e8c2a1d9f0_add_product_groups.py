"""add product groups and memberships

Revision ID: b4e8c2a1d9f0
Revises: 9b7f2c4d1a6e
Create Date: 2026-12-26 15:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b4e8c2a1d9f0"
down_revision: Union[str, None] = "9b7f2c4d1a6e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_groups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=240), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("default_unit", sa.String(length=16), nullable=False),
        sa.Column(
            "search_terms", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("attributes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "default_unit IN ('kg', 'L', 'each')", name="ck_product_group_default_unit"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_table(
        "product_group_memberships",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("group_id", sa.Uuid(), nullable=False),
        sa.Column("retailer_sku_id", sa.Uuid(), nullable=False),
        sa.Column("base_quantity", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("base_unit", sa.String(length=16), nullable=True),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "base_quantity IS NULL OR base_quantity > 0", name="ck_membership_base_positive"
        ),
        sa.CheckConstraint(
            "base_unit IS NULL OR base_unit IN ('kg', 'L', 'each')",
            name="ck_membership_base_unit",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="ck_membership_confidence"
        ),
        sa.ForeignKeyConstraint(["group_id"], ["product_groups.id"]),
        sa.ForeignKeyConstraint(["retailer_sku_id"], ["retailer_skus.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "retailer_sku_id", name="uq_group_sku"),
    )
    op.create_index(
        op.f("ix_product_group_memberships_group_id"),
        "product_group_memberships",
        ["group_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_group_memberships_retailer_sku_id"),
        "product_group_memberships",
        ["retailer_sku_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_product_group_memberships_retailer_sku_id"),
        table_name="product_group_memberships",
    )
    op.drop_index(
        op.f("ix_product_group_memberships_group_id"),
        table_name="product_group_memberships",
    )
    op.drop_table("product_group_memberships")
    op.drop_table("product_groups")
