"""add catalog scopes and scalability indexes

Revision ID: d2e3f4a5b6c7
Revises: c9d1e2f3a4b5
Create Date: 2026-12-26 16:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "d2e3f4a5b6c7"
down_revision: Union[str, None] = "c9d1e2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "catalog_scopes",
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column(
            "pages",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("total_results", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("scope_key"),
    )
    op.create_index(
        op.f("ix_catalog_scopes_source_id"), "catalog_scopes", ["source_id"]
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_name_trgm ON retailer_skus "
        "USING gin (name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_brand_trgm ON retailer_skus "
        "USING gin (brand gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_size_text_trgm ON retailer_skus "
        "USING gin (size_text gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_category_path_trgm ON retailer_skus "
        "USING gin (category_path gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_external_sku_trgm ON retailer_skus "
        "USING gin (external_sku gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_product_groups_name_trgm ON product_groups "
        "USING gin (name gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_product_groups_search_terms_trgm ON product_groups "
        "USING gin ((search_terms::text) gin_trgm_ops)"
    )
    op.create_index(
        "ix_raw_documents_retailer_request_fetched",
        "raw_documents",
        ["retailer_id", "request_key", "fetched_at"],
    )
    op.create_index(
        "ix_price_observations_observed_at", "price_observations", ["observed_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_price_observations_observed_at", table_name="price_observations")
    op.drop_index(
        "ix_raw_documents_retailer_request_fetched", table_name="raw_documents"
    )
    op.execute("DROP INDEX IF EXISTS ix_product_groups_search_terms_trgm")
    op.execute("DROP INDEX IF EXISTS ix_product_groups_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_external_sku_trgm")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_category_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_size_text_trgm")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_brand_trgm")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_name_trgm")
    op.drop_index(op.f("ix_catalog_scopes_source_id"), table_name="catalog_scopes")
    op.drop_table("catalog_scopes")
