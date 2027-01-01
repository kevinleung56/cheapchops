"""retire legacy canonical layer

Converts canonical memberships to curated membership source, backfills any
missing curated groups/memberships from canonical data, then drops the legacy
canonical_items and sku_matches tables.

Revision ID: 20270101a1b2
Revises: f1a2b3c4d5e6
Create Date: 2027-01-01 20:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20270101a1b2"
down_revision: Union[str, None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1) Existing canonical memberships become curated memberships in place.
    op.execute(
        "UPDATE product_group_memberships SET source = 'curated' "
        "WHERE source = 'canonical'"
    )
    # 2) Backfill any active canonical item that lacks a curated group.
    op.execute(
        """
        INSERT INTO product_groups
            (id, slug, name, category, default_unit, search_terms, attributes,
             source, active, created_at, updated_at)
        SELECT gen_random_uuid(), ci.slug, ci.name, ci.category, ci.default_unit,
               ci.search_terms, jsonb_build_object('curated', true),
               'curated', true, now(), now()
        FROM canonical_items ci
        WHERE ci.active IS TRUE
          AND EXISTS (
              SELECT 1 FROM sku_matches sm
              WHERE sm.canonical_item_id = ci.id AND sm.active IS TRUE
          )
          AND NOT EXISTS (
              SELECT 1 FROM product_groups pg WHERE pg.slug = ci.slug
          )
        """
    )
    # 3) Backfill missing memberships for those groups (curated confidence 1.0).
    op.execute(
        """
        INSERT INTO product_group_memberships
            (id, group_id, retailer_sku_id, base_quantity, base_unit, confidence,
             source, is_primary, active, notes, attributes, created_at, updated_at)
        SELECT gen_random_uuid(), pg.id, sm.retailer_sku_id, sm.base_quantity,
               sm.base_unit, 1.0, 'curated', true, true, sm.notes, '{}'::jsonb,
               now(), now()
        FROM sku_matches sm
        JOIN canonical_items ci
          ON ci.id = sm.canonical_item_id AND ci.active IS TRUE
        JOIN product_groups pg ON pg.slug = ci.slug
        WHERE sm.active IS TRUE
          AND NOT EXISTS (
              SELECT 1 FROM product_group_memberships m
              WHERE m.group_id = pg.id
                AND m.retailer_sku_id = sm.retailer_sku_id
          )
        """
    )
    # 4) Refresh cached counts for curated groups.
    op.execute(
        """
        UPDATE product_groups pg
        SET member_count = sub.members,
            comparable_offer_count = sub.comparable
        FROM (
            SELECT g.id,
                   count(m.id) FILTER (WHERE m.active IS TRUE) AS members,
                   count(m.id) FILTER (
                       WHERE m.active IS TRUE AND m.confidence >= 0.75
                   ) AS comparable
            FROM product_groups g
            LEFT JOIN product_group_memberships m ON m.group_id = g.id
            WHERE g.source = 'curated'
            GROUP BY g.id
        ) sub
        WHERE pg.id = sub.id
        """
    )
    op.drop_index(op.f("ix_sku_matches_retailer_sku_id"), table_name="sku_matches")
    op.drop_index(op.f("ix_sku_matches_canonical_item_id"), table_name="sku_matches")
    op.drop_table("sku_matches")
    op.drop_table("canonical_items")
    op.create_index(
        "ix_retailer_skus_gtin",
        "retailer_skus",
        ["gtin"],
        unique=False,
        postgresql_where=sa.text("gtin IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_retailer_skus_gtin", table_name="retailer_skus")
    op.create_table(
        "canonical_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("default_unit", sa.String(length=16), nullable=False),
        sa.Column("gpc_code", sa.String(length=16), nullable=True),
        sa.Column("gtin", sa.String(length=32), nullable=True),
        sa.Column("search_terms", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("default_unit IN ('kg', 'L', 'each')", name="ck_canonical_default_unit"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slug"),
    )
    op.create_table(
        "sku_matches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("canonical_item_id", sa.Uuid(), nullable=False),
        sa.Column("retailer_sku_id", sa.Uuid(), nullable=False),
        sa.Column("base_quantity", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("base_unit", sa.String(length=16), nullable=False),
        sa.Column("match_source", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("suspended_reason", sa.String(length=80), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("base_unit IN ('kg', 'L', 'each')", name="ck_match_base_unit"),
        sa.CheckConstraint("base_quantity > 0", name="ck_match_base_quantity_positive"),
        sa.ForeignKeyConstraint(["canonical_item_id"], ["canonical_items.id"]),
        sa.ForeignKeyConstraint(["retailer_sku_id"], ["retailer_skus.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("canonical_item_id", "retailer_sku_id", name="uq_match_item_sku"),
    )
    op.create_index(
        op.f("ix_sku_matches_canonical_item_id"),
        "sku_matches",
        ["canonical_item_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_sku_matches_retailer_sku_id"),
        "sku_matches",
        ["retailer_sku_id"],
        unique=False,
    )
    # Restore curated groups/memberships as canonical rows on downgrade.
    op.execute(
        """
        INSERT INTO canonical_items
            (id, slug, name, category, default_unit, search_terms, active,
             created_at, updated_at)
        SELECT id, slug, name, category, default_unit, search_terms, true,
               created_at, updated_at
        FROM product_groups WHERE source = 'curated'
        ON CONFLICT (slug) DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE product_group_memberships SET source = 'canonical'
        WHERE source = 'curated'
        """
    )
