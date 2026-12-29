"""add retailer search text and cached group scope counts

Revision ID: f1a2b3c4d5e6
Revises: e9f0a1b2c3d4
Create Date: 2026-12-29 19:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "e9f0a1b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SEARCH_TEXT_EXPRESSION = (
    "lower(coalesce(name, '') || ' ' || coalesce(brand, '') || ' ' || "
    "coalesce(size_text, '') || ' ' || coalesce(external_sku, ''))"
)


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.add_column(
        "retailer_skus",
        sa.Column(
            "search_text",
            sa.Text(),
            sa.Computed(SEARCH_TEXT_EXPRESSION, persisted=True),
            nullable=True,
        ),
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_search_text_trgm "
        "ON retailer_skus USING gin (search_text gin_trgm_ops)"
    )
    op.add_column("product_groups", sa.Column("member_count", sa.Integer(), nullable=True))
    op.add_column(
        "product_groups",
        sa.Column("comparable_offer_count", sa.Integer(), nullable=True),
    )
    # Backfill the cached counts for every group so the hot catalogue scope
    # query never has to re-aggregate memberships/current prices at startup.
    op.execute(
        """
        WITH member_counts AS (
            SELECT group_id, count(*) AS n
            FROM product_group_memberships
            WHERE active IS TRUE AND base_quantity IS NOT NULL
            GROUP BY group_id
        ),
        comparable_counts AS (
            SELECT m.group_id, count(*) AS n
            FROM product_group_memberships m
            JOIN product_groups g ON g.id = m.group_id AND g.active IS TRUE
            JOIN retailer_skus s ON s.id = m.retailer_sku_id AND s.active IS TRUE
            JOIN retailers r ON r.id = s.retailer_id AND r.active IS TRUE
            JOIN current_prices cp ON cp.retailer_sku_id = s.id
            JOIN locations l ON l.id = cp.location_id AND l.is_default IS TRUE
            WHERE m.active IS TRUE
              AND m.base_quantity IS NOT NULL
              AND m.confidence >= 0.75
              AND m.base_unit = g.default_unit
            GROUP BY m.group_id
        ),
        counts AS (
            SELECT g.id,
                   COALESCE(mc.n, 0)::integer AS member_count,
                   COALESCE(cc.n, 0)::integer AS comparable_offer_count
            FROM product_groups g
            LEFT JOIN member_counts mc ON mc.group_id = g.id
            LEFT JOIN comparable_counts cc ON cc.group_id = g.id
        )
        UPDATE product_groups g
        SET member_count = c.member_count,
            comparable_offer_count = c.comparable_offer_count
        FROM counts c
        WHERE g.id = c.id
        """
    )


def downgrade() -> None:
    op.drop_column("product_groups", "comparable_offer_count")
    op.drop_column("product_groups", "member_count")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_search_text_trgm")
    op.drop_column("retailer_skus", "search_text")
