"""add catalog sweeps and sku lifecycle

Revision ID: c9d1e2f3a4b5
Revises: b4e8c2a1d9f0
Create Date: 2026-12-26 15:30:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c9d1e2f3a4b5"
down_revision: Union[str, None] = "b4e8c2a1d9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "retailer_skus",
        sa.Column("lifecycle_status", sa.String(length=16), nullable=False, server_default="active"),
    )
    op.add_column(
        "retailer_skus",
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "retailer_skus",
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "retailer_skus",
        sa.Column("missing_sweeps", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "retailer_skus",
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "retailer_skus",
        sa.Column("removal_reason", sa.String(length=80), nullable=True),
    )
    op.create_check_constraint(
        "ck_sku_lifecycle_status",
        "retailer_skus",
        "lifecycle_status IN ('active', 'missing', 'withdrawn')",
    )

    op.create_table(
        "catalog_sweeps",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("expected_pages", sa.Integer(), nullable=False),
        sa.Column("succeeded_pages", sa.Integer(), nullable=False),
        sa.Column("total_results", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('running', 'complete', 'failed')",
            name="ck_catalog_sweep_status",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_catalog_sweeps_source_id"), "catalog_sweeps", ["source_id"])
    op.create_index(op.f("ix_catalog_sweeps_scope_key"), "catalog_sweeps", ["scope_key"])

    op.create_table(
        "catalog_sweep_pages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sweep_id", sa.Uuid(), nullable=False),
        sa.Column("request_key", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed')",
            name="ck_catalog_sweep_page_status",
        ),
        sa.ForeignKeyConstraint(["sweep_id"], ["catalog_sweeps.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sweep_id", "request_key", name="uq_catalog_sweep_page"),
    )
    op.create_index(
        op.f("ix_catalog_sweep_pages_sweep_id"),
        "catalog_sweep_pages",
        ["sweep_id"],
    )

    op.create_table(
        "catalog_sku_presence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("retailer_sku_id", sa.Uuid(), nullable=False),
        sa.Column("last_seen_sweep_id", sa.Uuid(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("missing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("missing_sweeps", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["retailer_sku_id"], ["retailer_skus.id"]),
        sa.ForeignKeyConstraint(["last_seen_sweep_id"], ["catalog_sweeps.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "retailer_sku_id", name="uq_catalog_scope_sku"),
    )
    op.create_index(
        op.f("ix_catalog_sku_presence_scope_key"),
        "catalog_sku_presence",
        ["scope_key"],
    )
    op.create_index(
        op.f("ix_catalog_sku_presence_retailer_sku_id"),
        "catalog_sku_presence",
        ["retailer_sku_id"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_catalog_sku_presence_retailer_sku_id"), table_name="catalog_sku_presence"
    )
    op.drop_index(op.f("ix_catalog_sku_presence_scope_key"), table_name="catalog_sku_presence")
    op.drop_table("catalog_sku_presence")
    op.drop_index(op.f("ix_catalog_sweep_pages_sweep_id"), table_name="catalog_sweep_pages")
    op.drop_table("catalog_sweep_pages")
    op.drop_index(op.f("ix_catalog_sweeps_scope_key"), table_name="catalog_sweeps")
    op.drop_index(op.f("ix_catalog_sweeps_source_id"), table_name="catalog_sweeps")
    op.drop_table("catalog_sweeps")
    op.drop_constraint("ck_sku_lifecycle_status", "retailer_skus", type_="check")
    op.drop_column("retailer_skus", "removal_reason")
    op.drop_column("retailer_skus", "withdrawn_at")
    op.drop_column("retailer_skus", "missing_sweeps")
    op.drop_column("retailer_skus", "missing_since")
    op.drop_column("retailer_skus", "last_verified_at")
    op.drop_column("retailer_skus", "lifecycle_status")
